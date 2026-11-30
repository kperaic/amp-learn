"""Run interactively on the owner's Mac; never prints OAuth tokens/secrets."""
import getpass
import json
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    rclone = shutil.which("rclone") or "/private/tmp/amp-learn-rclone/rclone"
    if not Path(rclone).is_file():
        sys.exit("Rclone nije pronađen. Zatraži ponovno pripremanje alata.")
    client_id = getpass.getpass("Zalijepi Google Client ID (unos je skriven): ").strip()
    secret = getpass.getpass("Zalijepi Google Client secret (unos je skriven): ").strip()
    if not client_id.endswith(".apps.googleusercontent.com") or not secret:
        sys.exit("Nedostaje ispravan Client ID ili Client secret.")
    print("Otvara se Google prijava. Odaberi svoj Drive račun i odobri pristup aplikaciji AMP Learn Backup.", flush=True)
    result = subprocess.run([rclone, "config", "create", "amp-learn-backup", "drive",
                             "client_id", client_id, "client_secret", secret,
                             "scope", "drive.file", "config_is_local", "true"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        sys.exit("Povezivanje nije dovršeno. Javi poruku prikazanu u Google prozoru, bez tajnih podataka.")
    result = subprocess.run([rclone, "mkdir", "amp-learn-backup:AMP Learn backup"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        sys.exit("Prijava je završena, ali izrada mape nije uspjela. Token ne šalji u chat.")
    result = subprocess.run([rclone, "lsjson", "amp-learn-backup:", "--dirs-only", "--max-depth", "1"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if result.returncode:
        sys.exit("Provjera mape nije uspjela.")
    folders = [item for item in json.loads(result.stdout) if item.get("Name") == "AMP Learn backup"]
    if len(folders) != 1 or not folders[0].get("ID"):
        sys.exit("Nije pronađen jedinstven ID mape. Nemoj nasumično odabrati mapu.")
    print("Povezano. U GitHub Actions → Variables dodaj:")
    print("AMP_BACKUP_DRIVE_FOLDER_ID = " + folders[0]["ID"])
    print("ID mape nije lozinka. OAuth token je spremljen u lokalnu rclone konfiguraciju; ne šalji ga u chat.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Prekinuto.")
