# Tjedni backup AMP Learna na Google Drive

Status 2026-11-30: korisnik je odobrio objavu workflowa na main. Pristupi i ID mape su uneseni prema potvrdi korisnika; vlastiti Google OAuth klijent je prebačen u production. Lokalna Drive veza je potvrđena, ali cijeli export/prijenos i povrat još nisu testirani. Tjedni raspored i rotacija ostaju isključeni do prve provjere. Korisnik je odabrao tjedni raspored i zadnje dvije uspješne kopije. Nije potrebna pretplata na Supabase Pro. Potrošnja prijenosa, GitHub Actions minuta i Drive prostora ostaje pod limitima računa; ne pretpostavljati da je neograničeno besplatna.

Korisnik je potvrdio uspješan prvi puni backup: 30 Storage datoteka, 190324257 šifriranih bajtova. Naknadno je zatražio izostavljanje datoteka privitaka lekcija; njih čuva ručno. Postojeća puna kopija ostaje netaknuta ovom izmjenom. Prije budućeg uključivanja rotacije odvojeno sačuvati tu punu kopiju ako treba trajno ostati dostupna, jer rotacija inače zadržava samo zadnje dvije kopije. Povrat još nije testiran.

## Što se kopira

- Supabase CLI 3.0.0 izvozi roles.sql, schema.sql i data.sql službenim postupkom. Skripta odbija dump bez Auth users/identities i glavnih Learn tablica. Nije riječ samo o izvozu javnih REST tablica.
- Bajtovi svih objekata samo iz `module-covers`, s inventarom originalnih putanja i SHA-256 provjerama. Lokalni numerički nazivi izbjegavaju pretvaranje putanja iz Storagea u lokalne putanje.
- Datoteke iz `lesson-attachments` ne preuzimaju se i nisu uključene. Zapisi o njima ostaju u bazi; korisnik mora zasebno sačuvati datoteke i njihove originalne Storage putanje za oporavak.
- Verzija koda i migracije; bez .env datoteka. Bunny videozapisi, SMTP/Bunny/Netlify postavke i tajne nisu dio kopije. Njih čuvati zasebno.
- Ako se Storage inventar promijeni tijekom izvoza, backup se zaustavlja. DB podaci dolaze iz pg_dump snapshot-a; raspored nije jamstvo distribuirane transakcije između baze i Storagea. Ne pokretati velike izmjene/uploade tijekom prve provjere povrata.

Paket se šifrira AES-256 preko GPG-a. Prije slanja testira se dešifriranje; nakon slanja preuzima se šifrirani paket i uspoređuje SHA-256. To dokazuje cjelovitost prijenosa, ne potpunost postupka oporavka.

## Jednokratno povezivanje — bez slanja tajni u chat

Repozitorij: `kperaic/amp-learn`. U GitHub Settings → Secrets and variables → Actions dodati:

| Vrsta | Ime | Izvor |
| --- | --- | --- |
| Secret | `AMP_BACKUP_DB_URL` | Supabase Learn → Connect → Session pooler, port 5432; postgres.<project-ref>, stvarna DB lozinka URL-encoded. Projekt mora biti `ozcjishpcyhoghqgpgau`. Ne koristiti transaction pooler na 6543. |
| Secret | `AMP_BACKUP_STORAGE_KEY` | Postojeći Learn serverski secret/service-role ključ. Nikad Portal ključ ili publishable ključ. |
| Secret | `AMP_BACKUP_PASSPHRASE` | Nasumična lozinka od najmanje 32 znaka. Kopiju trajno spremiti u password manager; bez nje se backup ne može otvoriti. |
| Secret | `AMP_BACKUP_DRIVE_TOKEN` | JSON token iz zasebne rclone OAuth autorizacije, uključujući refresh_token. |
| Secret | `AMP_BACKUP_DRIVE_CLIENT_ID`, `AMP_BACKUP_DRIVE_CLIENT_SECRET` | Isti Google OAuth klijent kojim je izdan token. |
| Variable | `AMP_BACKUP_DRIVE_FOLDER_ID` | ID zasebne mape koju je stvorio isti rclone OAuth klijent. |
| Variable | `AMP_BACKUP_ENABLED` | Za početak `false`. |
| Variable | `AMP_BACKUP_RETENTION_ENABLED` | Za početak `false`. |

### Google Drive autorizacija

ChatGPT Google Drive konektor ne daje GitHub Actionsu svoje vjerodajnice. Potreban je zaseban rclone pristup. Na pouzdanom računalu instalirati službeni rclone, pokrenuti `rclone config`, stvoriti remote `drive`, tip Google Drive, scope **drive.file**, pa dovršiti Google prijavu. Taj scope vidi samo datoteke/mape koje taj klijent stvori; ne treba pristup svim privatnim Drive datotekama. Ne koristiti service account za osobni My Drive.

S istim remoteom napraviti:

```sh
rclone mkdir 'drive:AMP Learn backup'
rclone lsjson drive: --dirs-only
```

Iz liste uzeti ID točno te mape kao GitHub variable. Ne objavljivati izlaz konfiguracije/tokena u chat. Token preuzeti iz lokalnog rclone config-a u GitHub Secret; datoteku ne commitati. Vlastiti OAuth klijent je obavezan: rcloneov zajednički client_id gasi se tijekom 2026. Ako je Google OAuth projekt u Testing statusu, refresh token može isteći nakon sedam dana — prije automatike riješiti status aplikacije/dugotrajnu autorizaciju prema Google pravilima. Sama mapa stvorena kroz drugi Drive konektor neće biti vidljiva scopeu drive.file.

## Aktivacija i provjera

1. Dodati pristupe, odobriti objavu workflowa na `main` (raspored se izvršava na default grani; držati `main` kao default).
2. U GitHub Actions ručno pokrenuti **AMP Learn weekly backup** na main. Dok je enabled=false, ručno pokretanje radi, raspored ne radi. Provjeriti zelenu izvršenu radnju i novu `.tar.gz.gpg` datoteku u Drive mapi. Log navodi broj datoteka i šifriranu veličinu, bez sadržaja i vjerodajnica.
3. Preuzeti kopiju i na pouzdanom računalu pokrenuti `gpg --output backup.tar.gz --decrypt <ime-kopije.tar.gz.gpg>`. GPG pita lozinku. Raspakirati i provjeriti `checksums.json`. Ne uploadati dešifrirani paket na GitHub.
4. U izoliranom testnom Supabase projektu pratiti službeni restore postupak za roles/schema/data i upravljane sheme; provjeriti Auth UUID-ove, profile, module, lekcije, dodjele i napredak. Prilagodbe Storage RLS-a sačuvane su i u migracijama, ali primijenjene migracije ne pokretati slijepo preko obnovljene sheme. Naslovne slike vratiti kroz Storage API koristeći bucket/path iz manifest.json. Privitke vratiti iz korisnikove zasebne kopije na originalne putanje iz baze, a ne SQL upisima u storage.objects. Provjeriti stvarno preuzimanje obnovljenog privitka i prijavu testnog računa. Ne testirati restore preko produkcijske baze.
5. Tek nakon uspješne provjere povrata postaviti obje varijable na `true`. Time se uključuje nedjeljni raspored i rotacija na dvije kopije. Nije potreban novi deploy aplikacije za promjenu tih varijabli.
6. Uključiti GitHub Actions obavijesti o neuspjehu i povremeno provjeriti datum zadnje kopije. Raspored može kasniti ili biti propušten; nema garancije točno sedam dana između kopija.

Raspored: nedjelja 03:17 UTC, odnosno 04:17 Zagreb zimi i 05:17 ljeti. Svaka kopija ima zasebno ime. Nema prepisivanja jedine postojeće kopije. Nakon potvrđene nove kopije trajno se brišu samo starije datoteke koje odgovaraju strogom Learn backup obrascu; korisničke datoteke i `.partial` uploadovi se ne brišu. Neuspjeli `.partial` paketi mogu se ručno ukloniti nakon provjere; mogu trošiti dodatni prostor. Za izradu nove kopije privremeno treba prostor i za treću kopiju.

## Testiranje bez stvarnih podataka

`python3 -B -m unittest discover -s tests -p backup_test.py`

Testira izolaciju projekta, zadržavanje dvije kopije, zabranu brisanja nakon upload/hash greške i prvo pokretanje bez rotacije. Pravi CLI export, OAuth, kapacitet Drivea, prijenos i restore ostaju obavezna jednokratna provjera nakon povezivanja. Aplikacijski testovi/build nisu ponavljani jer kod aplikacije nije promijenjen.

Izvori: [Supabase backup/restore](https://supabase.com/docs/guides/platform/migrating-within-supabase/backup-restore), [rclone Drive scopes](https://rclone.org/drive/#scopes), [GitHub schedule](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

Postavljanje 2026-11-30: korisnik je potvrdio unos DB URL-a, Storage ključa i passphrase secreta u GitHub. Lokalni remote `amp-learn-drive` radi, ali koristi zajednički client_id. Njime je stvorena prazna mapa `AMP Learn backup`. Nakon prelaska na vlastiti OAuth klijent sa scopeom drive.file treba napraviti mapu tim novim klijentom i koristiti njezin ID; ne pretpostavljati da će stara mapa biti dostupna. Token i vlastiti client credentials još nisu potvrđeni u GitHubu.

Korisnik je nakon izrade vlastitog OAuth klijenta ponovno povezao remote `amp-learn-backup` i potvrdio spremanje ID-a nove mape te tokena u GitHub. Lokalno su potvrđeni client credentials, scope drive.file i postojanje tokena bez ispisivanja vrijednosti. GitHub Secrets nisu neovisno provjereni; prvo ručno pokretanje validira konfiguraciju.
