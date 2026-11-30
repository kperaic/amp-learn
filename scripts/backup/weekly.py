"""Read-only Learn export; encrypted Drive publication and verified retention.
Never imports application .env files or writes to the application database.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from urllib.parse import quote, urlparse, parse_qsl, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

PROJECT = "ozcjishpcyhoghqgpgau"
ORIGIN = f"https://{PROJECT}.supabase.co"
# Lesson attachment bytes are backed up manually by the owner; DB records remain included.
BUCKETS = ("module-covers",)
ARCHIVE = re.compile(r"amp-learn-\d{8}T\d{6}Z-[0-9]+-[0-9]+\.tar\.gz\.gpg\Z")


class BackupError(Exception):
    pass


def step(label, action, *args):
    # Labels are fixed strings, never provider messages, URLs or configuration values.
    print(f"Backup step: {label}", flush=True)
    try:
        return action(*args)
    except BackupError:
        raise
    except HTTPError as error:
        raise BackupError(f"{label}: HTTP {error.code}; check service credentials and permissions") from None
    except Exception as error:
        raise BackupError(f"{label}: {type(error).__name__}; provider details withheld to protect secrets") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise BackupError("Unexpected Storage redirect; stopped before forwarding credentials")


def command(args, *, env=None, input=None):
    # Never echo commands/errors: provider diagnostics may contain credentials/URLs.
    result = subprocess.run(args, env=env, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise BackupError(f"{Path(args[0]).name} operation failed; previous backups preserved")
    return result.stdout


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def settings():
    names = ("DB_URL", "STORAGE_KEY", "PASSPHRASE", "DRIVE_TOKEN", "DRIVE_FOLDER_ID", "DRIVE_CLIENT_ID", "DRIVE_CLIENT_SECRET")
    values = {name: os.environ.get(f"AMP_BACKUP_{name}", "") for name in names}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise BackupError("Missing GitHub configuration: " + ", ".join(missing))
    parsed = urlparse(values["DB_URL"])
    direct = parsed.hostname == f"db.{PROJECT}.supabase.co" and parsed.username == "postgres"
    pooler = (parsed.hostname or "").endswith(".pooler.supabase.com") and parsed.username == f"postgres.{PROJECT}"
    if parsed.scheme not in ("postgres", "postgresql") or not (direct or pooler) or parsed.port not in (None, 5432):
        raise BackupError("Use the Learn project's direct or SESSION pooler connection on port 5432")
    query = dict(parse_qsl(parsed.query))
    query["sslmode"] = "require"
    values["DB_URL"] = parsed._replace(query=urlencode(query)).geturl()
    if len(values["PASSPHRASE"]) < 32 or "\n" in values["PASSPHRASE"]:
        raise BackupError("Use a randomly generated encryption passphrase of at least 32 characters")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", values["DRIVE_FOLDER_ID"]):
        raise BackupError("Invalid dedicated Drive folder ID")
    try:
        token = json.loads(values["DRIVE_TOKEN"])
    except (ValueError, TypeError):
        raise BackupError("AMP_BACKUP_DRIVE_TOKEN must contain the complete rclone token JSON") from None
    if not isinstance(token, dict):
        raise BackupError("AMP_BACKUP_DRIVE_TOKEN must be a JSON object")
    if not token.get("refresh_token"):
        raise BackupError("Drive OAuth refresh token is required")
    return values


class Storage:
    def __init__(self, key):
        self.headers = {"apikey": key, "Authorization": f"Bearer {key}"}
        self.opener = build_opener(NoRedirect())

    def inventory(self):
        files = []
        for bucket in BUCKETS:
            pending, seen = [""], set()
            while pending:
                prefix = pending.pop()
                if prefix in seen:
                    raise BackupError("Repeated Storage prefix")
                seen.add(prefix)
                offset = 0
                while True:
                    body = json.dumps({"prefix": prefix, "limit": 100, "offset": offset,
                                       "sortBy": {"column": "name", "order": "asc"}}).encode()
                    request = Request(f"{ORIGIN}/storage/v1/object/list/{bucket}", data=body,
                                      headers={**self.headers, "Content-Type": "application/json"})
                    with self.opener.open(request, timeout=60) as response:
                        page = json.load(response)
                    if not isinstance(page, list):
                        raise BackupError("Invalid Storage listing")
                    for item in page:
                        name = item["name"]
                        if not name or name in (".", "..") or "/" in name:
                            raise BackupError("Unexpected Storage object name")
                        path = f"{prefix}{name}"
                        if item.get("id") is None:
                            pending.append(path + "/")
                        else:
                            files.append({"bucket": bucket, "path": path, "id": item["id"],
                                          "updated_at": item.get("updated_at"),
                                          "metadata": item.get("metadata")})
                    if len(page) < 100:
                        break
                    offset += len(page)
        return sorted(files, key=lambda item: (item["bucket"], item["path"]))

    def download(self, item, destination):
        request = Request(f"{ORIGIN}/storage/v1/object/authenticated/{item['bucket']}/{quote(item['path'], safe='/')}",
                          headers=self.headers)
        with self.opener.open(request, timeout=120) as response, destination.open("wb") as output:
            shutil.copyfileobj(response, output, 1024 * 1024)
        expected = (item.get("metadata") or {}).get("size")
        if expected is not None and destination.stat().st_size != int(expected):
            raise BackupError("Storage file size mismatch")


def validate_data_export(data):
    for table in ("auth.users", "auth.identities", "public.profiles", "public.modules", "public.lessons"):
        schema, name = table.split(".")
        # pg_dump can quote identifiers, including when --quote-all-identifiers is used.
        identifier = rf'(?:"{schema}"|{schema})\.(?:"{name}"|{name})'
        if not re.search(r"^COPY\s+" + identifier + r"\s*\([^\r\n]*\)\s+FROM stdin;\s*$", data, re.MULTILINE):
            raise BackupError(f"Database export lacks required COPY data for {table}")


def obsolete(names):
    # Never match user files, incomplete uploads, folders or backups of other apps.
    return sorted({name for name in names if ARCHIVE.fullmatch(name)}, reverse=True)[2:]


def publish(archive, env, verify_dir, retention):
    target = "drive:" + archive.name
    pending = target + ".partial"
    command(["rclone", "copyto", str(archive), pending], env=env)
    # Download the whole ciphertext to disk: validates bytes without trusting upload status.
    check = verify_dir / archive.name
    command(["rclone", "copyto", pending, str(check)], env=env)
    if digest(check) != digest(archive):
        raise BackupError("Drive verification failed; previous backups preserved")
    command(["rclone", "moveto", pending, target], env=env)
    entries = json.loads(command(["rclone", "lsjson", "drive:", "--files-only"], env=env))
    matches = [item for item in entries if item.get("Name") == archive.name]
    if len(matches) != 1 or matches[0].get("Size") != archive.stat().st_size:
        raise BackupError("Completed Drive backup could not be verified")
    names = [item["Name"] for item in entries if not item.get("IsDir")]
    if len(names) != len(set(names)):
        raise BackupError("Duplicate Drive names; retention stopped")
    if retention:
        for name in obsolete(names):
            command(["rclone", "deletefile", "drive:" + name, "--drive-use-trash=false"], env=env)


def backup():
    os.umask(0o077)
    config = step("Validate configuration", settings)
    for tool in ("npx", "docker", "rclone", "gpg"):
        if not shutil.which(tool):
            raise BackupError(f"Missing backup utility: {tool}")
    with tempfile.TemporaryDirectory(prefix="amp-learn-backup-") as scratch:
        root = Path(scratch)
        payload = root / "payload"
        payload.mkdir()
        storage = Storage(config["STORAGE_KEY"])
        before = step("List Supabase Storage files", storage.inventory)
        cli = ["npx", "--yes", "supabase@3.0.0", "db", "dump", "--remote=" + config["DB_URL"]]
        for filename, flags in (("roles.sql", ["--role-only"]), ("schema.sql", []),
                                ("data.sql", ["--data-only", "--use-copy", "-x", "storage.buckets_vectors", "-x", "storage.vector_indexes"])):
            step(f"Export {filename}", command, [*cli, *flags, "-f", str(payload / filename)])
            if (payload / filename).stat().st_size == 0:
                raise BackupError("Empty database export")
        # Prevent accidentally accepting a public-only export without account identities.
        data = (payload / "data.sql").read_text()
        validate_data_export(data)
        objects = payload / "objects"
        objects.mkdir()
        manifest = []
        for index, item in enumerate(before):
            relative = f"objects/{index:08d}"
            destination = payload / relative
            step("Download Supabase Storage file", storage.download, item, destination)
            manifest.append({**item, "local_file": relative, "bytes": destination.stat().st_size,
                             "sha256": digest(destination)})
        if before != step("Recheck Supabase Storage inventory", storage.inventory):
            raise BackupError("Storage changed during backup; retry when uploads/deletions have finished")
        shutil.copytree(Path(__file__).resolve().parents[2] / "supabase/migrations", payload / "migrations")
        (payload / "manifest.json").write_text(json.dumps({"project": PROJECT, "created_at": datetime.now(timezone.utc).isoformat(),
            "git_sha": os.environ.get("GITHUB_SHA"), "files": manifest,
            "included_storage_buckets": list(BUCKETS),
            "excluded_storage_buckets": ["lesson-attachments"],
            "note": "Lesson attachment bytes are excluded and must be restored from the owner's separate copy. Database attachment records remain included. Bunny videos and external provider settings are not included."}, ensure_ascii=False, indent=2))
        checksums = {str(file.relative_to(payload)): digest(file) for file in payload.rglob("*") if file.is_file()}
        (payload / "checksums.json").write_text(json.dumps(checksums, indent=2))
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        name = f"amp-learn-{stamp}-{os.environ.get('GITHUB_RUN_ID', '0')}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}.tar.gz.gpg"
        archive = root / name
        plain = root / "backup.tar.gz"
        print("Backup step: Package and encrypt archive", flush=True)
        with tarfile.open(plain, "w:gz") as bundle:
            bundle.add(payload, arcname="amp-learn")
        gpg = ["gpg", "--homedir", str(root / "gnupg"), "--batch", "--yes", "--pinentry-mode", "loopback", "--passphrase-fd", "0"]
        (root / "gnupg").mkdir(mode=0o700)
        password = (config["PASSPHRASE"] + "\n").encode()
        command([*gpg, "--output", str(archive), "--symmetric", "--cipher-algo", "AES256", str(plain)], input=password)
        verified_plain = root / "verified.tar.gz"
        command([*gpg, "--output", str(verified_plain), "--decrypt", str(archive)], input=password)
        if digest(plain) != digest(verified_plain):
            raise BackupError("Local decrypt verification failed")
        env = {**os.environ, "RCLONE_CONFIG": str(root / "rclone.conf"),
               "RCLONE_CONFIG_DRIVE_TYPE": "drive", "RCLONE_CONFIG_DRIVE_SCOPE": "drive.file",
               "RCLONE_CONFIG_DRIVE_TOKEN": config["DRIVE_TOKEN"],
               "RCLONE_CONFIG_DRIVE_ROOT_FOLDER_ID": config["DRIVE_FOLDER_ID"]}
        for field in ("CLIENT_ID", "CLIENT_SECRET"):
            value = os.environ.get("AMP_BACKUP_DRIVE_" + field)
            if value:
                env["RCLONE_CONFIG_DRIVE_" + field] = value
        verification = root / "remote-check"
        verification.mkdir()
        step("Publish and verify on Google Drive", publish, archive, env, verification,
             os.environ.get("AMP_BACKUP_RETENTION_ENABLED") == "true")
        print(f"Verified encrypted backup: {len(manifest)} Storage files, {archive.stat().st_size} encrypted bytes.")
        print("Includes database and module covers; lesson attachment files are excluded (manual backup required).")
        print("Keep the decryption passphrase in your password manager; verify recovery separately.")


if __name__ == "__main__":
    try:
        backup()
    except BackupError as error:
        print(f"Backup stopped: {error}", flush=True)
        raise SystemExit(1)
    except Exception as error:
        # Deliberately omit provider responses/tracebacks containing secrets or object names.
        print(f"Backup stopped unexpectedly ({type(error).__name__}); previous completed backups were not replaced.", flush=True)
        raise SystemExit(1)
