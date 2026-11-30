import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("weekly", Path(__file__).parents[1] / "scripts/backup/weekly.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class BackupTests(unittest.TestCase):
    def test_inventory_requests_covers_only_and_never_attachment_files(self):
        import io
        storage = backup.Storage("fixture-key")
        cover = {"name": "cover.jpg", "id": "fixture", "metadata": {"size": 12}}
        with patch.object(storage.opener, "open", return_value=io.BytesIO(json.dumps([cover]).encode())) as opened:
            inventory = storage.inventory()
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(opened.call_args.args[0].full_url,
                         backup.ORIGIN + "/storage/v1/object/list/module-covers")
        self.assertEqual([(item["bucket"], item["path"]) for item in inventory],
                         [("module-covers", "cover.jpg")])

    def test_export_accepts_quoted_identifiers_but_requires_every_table(self):
        tables = ("auth.users", "auth.identities", "public.profiles", "public.modules", "public.lessons")
        for quoted in (True, False):
            statements = []
            for table in tables:
                identifier = '.'.join(f'"{part}"' for part in table.split('.')) if quoted else table
                statements.append(f'COPY {identifier} ("id") FROM stdin;\n\\.\n')
            backup.validate_data_export(''.join(statements))
            for index, table in enumerate(tables):
                with self.assertRaisesRegex(backup.BackupError, table):
                    backup.validate_data_export(''.join(statements[:index] + statements[index + 1:]))
        with self.assertRaises(backup.BackupError):
            backup.validate_data_export('-- COPY auth.users (id) FROM stdin;\n')

    def test_diagnostics_identify_stage_without_leaking_provider_details(self):
        from urllib.error import HTTPError
        for error, expected in (
            (HTTPError("https://secret.example/token", 401, "private secret", {}, None), "HTTP 401"),
            (ValueError("private secret"), "ValueError"),
        ):
            def fail():
                raise error
            with self.assertRaises(backup.BackupError) as caught:
                backup.step("List Supabase Storage files", fail)
            self.assertIn("List Supabase Storage files", str(caught.exception))
            self.assertIn(expected, str(caught.exception))
            self.assertNotIn("secret", str(caught.exception).replace("secrets", ""))

    def test_retention_only_matches_this_apps_completed_archives(self):
        names = [f"amp-learn-202611{day:02d}T031700Z-1-1.tar.gz.gpg" for day in [1, 8, 15]]
        extra = ["personal.zip", names[0] + ".partial", "amp-client-portal-20261101.tar.gz.gpg"]
        self.assertEqual(backup.obsolete(names + extra), names[:1])
        self.assertEqual(backup.obsolete(names[:2]), [])

    def publish_run(self, tamper=False, upload_failure=False, retention=True):
        calls = []
        old = "amp-learn-20261101T031700Z-1-1.tar.gz.gpg"
        recent = "amp-learn-20261108T031700Z-2-1.tar.gz.gpg"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "amp-learn-20261115T031700Z-3-1.tar.gz.gpg"
            archive.write_bytes(b"encrypted fixture")
            verify = root / "verify"
            verify.mkdir()
            def fake(args, **kwargs):
                calls.append(args)
                if args[1] == "copyto" and args[2] == str(archive):
                    if upload_failure:
                        raise backup.BackupError("Fixture upload failure")
                elif args[1] == "copyto":
                    Path(args[3]).write_bytes(b"corrupt" if tamper else archive.read_bytes())
                elif args[1] == "lsjson":
                    return json.dumps([{"Name": name, "Size": archive.stat().st_size, "IsDir": False}
                                       for name in [old, recent, archive.name]]).encode()
                return b""
            with patch.object(backup, "command", fake):
                if tamper or upload_failure:
                    with self.assertRaises(backup.BackupError):
                        backup.publish(archive, {}, verify, retention)
                else:
                    backup.publish(archive, {}, verify, retention)
        return calls, old

    def test_upload_or_verification_failure_never_deletes_previous_backups(self):
        for options in ({"tamper": True}, {"upload_failure": True}):
            calls, _ = self.publish_run(**options)
            self.assertFalse(any(args[1] in ("deletefile", "moveto") for args in calls))

    def test_retention_runs_only_after_verified_publication(self):
        calls, old = self.publish_run()
        self.assertEqual(calls[-1], ["rclone", "deletefile", "drive:" + old, "--drive-use-trash=false"])
        self.assertLess(next(i for i, a in enumerate(calls) if a[1] == "moveto"), len(calls)-1)

    def test_first_run_can_verify_without_any_retention(self):
        calls, _ = self.publish_run(retention=False)
        self.assertFalse(any(args[1] == "deletefile" for args in calls))

    def test_settings_reject_other_projects_and_require_refresh_token(self):
        env = {"AMP_BACKUP_DB_URL": "postgresql://postgres.other:password@aws-0-region.pooler.supabase.com:5432/postgres",
               "AMP_BACKUP_STORAGE_KEY": "fixture", "AMP_BACKUP_PASSPHRASE": "x" * 32,
               "AMP_BACKUP_DRIVE_TOKEN": '{"refresh_token":"fixture"}', "AMP_BACKUP_DRIVE_FOLDER_ID": "fixture",
               "AMP_BACKUP_DRIVE_CLIENT_ID": "fixture", "AMP_BACKUP_DRIVE_CLIENT_SECRET": "fixture"}
        with patch.dict(backup.os.environ, env, clear=True):
            with self.assertRaises(backup.BackupError):
                backup.settings()
            backup.os.environ["AMP_BACKUP_DB_URL"] = f"postgresql://postgres.{backup.PROJECT}:password@aws-0-region.pooler.supabase.com:5432/postgres"
            self.assertIn("sslmode=require", backup.settings()["DB_URL"])
            backup.os.environ["AMP_BACKUP_DRIVE_TOKEN"] = '{}'
            with self.assertRaises(backup.BackupError):
                backup.settings()
            for invalid in ('not-json-private-token', '[]', 'null'):
                backup.os.environ["AMP_BACKUP_DRIVE_TOKEN"] = invalid
                with self.assertRaises(backup.BackupError) as caught:
                    backup.settings()
                self.assertNotIn(invalid, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
