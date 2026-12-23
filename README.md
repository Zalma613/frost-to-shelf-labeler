# Frost-to-Shelf Labeler – Fresh Corner kiolvasztás- és HACCP-napló

Böngészőből használható alkalmazás a kiolvasztások rögzítésére: vonalkód vagy gyorsgomb → kiszámolt kiolvadási és fogyaszthatósági idő → bejegyzés a havi Word/Excel HACCP-naplóba → hőmatrica a **Niimbot B1** nyomtatón.

## Funkciók

- **Gyors kiolvasztás:** egy beolvasás vagy gyorsgomb, utána egy koppintás a **MENTÉS ÉS NYOMTATÁS** gombra.
- **Vonalkódok:** EAN-8/13, UPC, ITF, Code 128 és GS1-128. GS1 kódból a gyári lejárat automatikusan kiolvasható (AI 17/15). Kamerával vagy USB/Bluetooth vonalkód-olvasóval is működik.
- **Ismeretlen vonalkód:** azonnal megjelenik az „Új vonalkód!” űrlap. Mentés után a kiolvasztás folytatódik.
- **PIN nélkül felvett termék:** azonnal használható, de „jóváhagyásra vár” jelölést kap, amíg a vezető a Termékek fülön el nem menti. Egy vonalkód csak egy termékhez tartozhat; már kiadott kód nem vehető át.
- **Gyári lejárat:** a matricára soha nem kerül a gyári lejáratnál későbbi határidő (a feltüntetett nap még beleszámít). Lejárt vagy a lejárat előtt már ki nem olvadó termék nem rögzíthető.
- **Termékenként saját szabály:** kiolvadási óra, fogyaszthatóság napban és/vagy órában, számítási alap (kiolvadástól vagy kivételtől), gyorsgomb, kötelező gyári lejárat, egyedi matricaszöveg és külön sablon.
- **Sorszám termékenként:** minden terméknek saját futó száma van (a hotdog gyorsabban fogy, mint a wrap). A következő szám a terméknél állítható, az újrakezdés módja (soha / naponta / havonta) a Beállítások fülön.
- **Egész órás idők:** a matricán és a Word/Excel naplóban egész órák szerepelnek. A kerekítés csak a **matricára** vonatkozik: a kiolvadás felfelé, a fogyaszthatóság lefelé kerekedik, így a matricán soha nem áll későbbi határidő a valódinál. A napló (Word/Excel, adatbázis) a valódi, percre pontos időt tárolja. Átállítható percre pontosra.
- **Matrica:** bal oldalon a sorszám és a név, alatta kis „Fogyasztható / Consume by” felirat és a határidő, pl. `#4 Hotdog kifli` / `Fogyasztható / Consume by` / `2026.12.31. 15:00`. A matricára nem kerül logó.
- **Napló:** havi `output/haccp_ÉÉÉÉ_HH.docx` és `.xlsx` fájlok, amelyek a sablonból jönnek létre. Lásd: [templates/README.md](templates/README.md).
- **Word papírok a webappban:** a Napló fülön a „Word papírok” panelen .docx fájl tölthető fel, és a havi napló .docx fájlja is megnyitható. A papírok szövege és táblázatai közvetlenül a böngészőben szerkeszthetők (sor hozzáadása/törlése is), a formázás megmarad. A havi napló táblázata csak olvasható, mert az adatbázisból készül; a körülötte lévő szöveg (egység, hónap, felelős) írható, és az automatikus frissítések után is megmarad. Mentés előtt az előző változat az `output/backup` mappába kerül; ha közben új kiolvasztás került a fájlba, a mentés ütközést jelez. Csak a törzs szövege szerkeszthető (élőfej/élőláb, szövegdoboz, kép nem). Vezetői PIN kell hozzá.
- **Pulton lévő tételek:** a főképernyőn a még le nem zárt kiolvasztások, lejárat szerint rendezve (lejárt: piros, 3 órán belül lejáró: sárga). „Elfogyott” / „Kidobva” gombbal zárhatók. Lejárt tétel csak külön megerősítéssel zárható „Elfogyott”-ként, a selejt pedig nem lehet több a kivett mennyiségnél.
- **Nyomon követhető napló:** a visszavont rögzítés sora nem törlődik, hanem „VISSZAVONVA” jelöléssel megmarad a Napló fülön és a Word/Excel naplóban is. A sorszám nem áll vissza, mert a matrica már ki lehet nyomtatva. Visszavonni 10 percig csak a rögzítő eszközről lehet, utána vezetői PIN-nel. Utólagos javításhoz a vezető megjegyzést írhat a tételhez (ceruza a Napló fülön), ez is bekerül a havi fájlokba. A visszavonás, lezárás, selejt, megjegyzés és a termékek módosítása a „Módosítások” listában látszik; ezek a bejegyzések nem írhatók át és nem törölhetők.
- **Nyitott Word/Excel:** ha a havi fájl éppen nyitva van, egyik fájl sem változik; a módosítás a következő kiolvasztáskor, letöltéskor vagy indításkor magától bekerül.
- **Darabszám-kérdés:** a Beállításokban kapcsolható („Beolvasás után kérdezze meg a darabszámot”, alapból ki). Kikapcsolva a beolvasás közvetlenül a megerősítő képernyőre visz, ahol a léptetővel állítható a darabszám.
- **Új verzió jelzése:** a szerver a kódja hash-éből verziót számol (`GET /api/version`). Ha frissítés után a nyitott oldal eltérő verziót lát (5 percenként ellenőrzi), „Új verzió érhető el” sáv jelenik meg, koppintásra újratölt. A felület fájljai minden betöltéskor újraellenőrződnek (`no-cache`, ETag).
- **Egyedi matrica:** csak vezetői PIN-nel nyomtatható, naplózódik, és határidős (dátumos) szöveg nem engedett.
- **Matrica szerkesztése:** a 2 soros szöveg nyomtatás előtt átírható. Van egyedi matrica mód is, naplózás nélkül.
- **Halvány logó:** a B1 nem tud szürkét nyomtatni, ezért a halvány hatást ritkított pontminta adja.
- **Márka:** a `static/img/brand/` mappában vannak a frost-to-shelf-labeler logók (mark, badge, lockup, wordmark).
- **Admin:** termékek kezelése, beállítások és sablon feltöltése, opcionális PIN-kóddal.
- **Óraátállítás:** a „+8 óra” mindig 8 valódi órát jelent.

## Telepítés és indítás

Python 3.11 vagy újabb kell.

### Windows (telepítővel, Python nélkül)
Töltsd le a legfrissebb `FrostToShelf-Setup-x.y.z.exe` fájlt a GitHub **Releases** oldalról, és futtasd. Rendszergazdai jog nem kell. Indítás után a böngésző magától megnyílik a http://localhost:8000 címen. Az adatok (adatbázis, napló, sablonok) a `%LOCALAPPDATA%\FrostToShelf` mappában vannak, és frissítéskor megmaradnak.
Új kiadás: írd át a `VERSION` fájlt (pl. `1.1.0`), és told a `main` ágra: a GitHub Actions megépíti a telepítőt, és `v1.1.0` kiadásként csatolja. (Tag pusholása is működik.) Ha a `vX.Y.Z` kiadás már létezik, a `main`-re pusholt újabb commit nem írja felül: a workflow kiírja, hogy „A vX.Y.Z már kiadva; emeld a VERSION-t.”

#### Aláíratlan telepítők
A telepítők **nincsenek kódaláírással ellátva**, ezért az első indításkor az operációs rendszer figyelmeztet:
- **Windows SmartScreen:** „További információ” → **Futtatás mindenképp**.
- **macOS** („sérült” vagy „nem ellenőrizhető fejlesztő”): jobb klikk az appon → **Megnyitás**, vagy terminálban: `xattr -dr com.apple.quarantine /Applications/FrostToShelf.app`.
- **Linux (.deb):** `sudo apt install ./FrostToShelf-*.deb`.

### macOS (.dmg)
A csomagolt app megnyitáskor kis ablakot mutat: a szerver állapotát, a gépen és a hálózaton elérhető címet, a telefonos QR-kódot és a „Leállítás és kilépés” gombot. Az ablak bezárása leállítja a szervert. Fejlesztéskor bárhol: `python run.py --gui` (Tk kell hozzá), ablak nélkül: `--no-gui`. Az app nincs aláírva: első indításkor jobb klikk → Megnyitás.

### Windows (Pythonnal)
1. Telepítsd a Pythont a [python.org](https://www.python.org/downloads/) oldalról, és pipáld be az „Add to PATH” opciót.
2. Kattints duplán a `start_windows.bat` fájlra. Első indításkor magától telepíti a szükséges csomagokat.
3. Nyisd meg a böngészőben: https://localhost:8000 (az első alkalommal figyelmeztet: Speciális → Tovább)

### Linux / Raspberry Pi
```sh
chmod +x start_linux.sh
./start_linux.sh
```

### Android tablet (Termux) – a szerver magán a tableten fut
```sh
pkg install python python-pillow python-lxml rust
pip install -r requirements.txt
python run.py
```
Ezután a tablet Chrome böngészőjében nyisd meg a `https://localhost:8000` címet (első alkalommal: Speciális → Tovább). Ha csak a tableten használod, `python run.py --host 127.0.0.1` sima HTTP-n indul, ott a kamera és a Web Bluetooth localhoston HTTPS nélkül is működik.
> Megjegyzés: Termuxon a `pydantic-core` és a `cryptography` fordítása hosszú lehet. Ha gond van vele, egy kis Windows/Linux gép egyszerűbb és stabilabb megoldás.

### Hálózat és biztonság
- A szerver alapból a **teljes helyi hálózaton** elérhető (`0.0.0.0`). Aki eléri a gépet, az eléri az alkalmazást is.
- Ha csak ugyanazon a gépen használod, indítsd így: `python run.py --host 127.0.0.1`.
- Tableten, telefonon, másik gépről érve HTTPS kell (alapból az, lásd lent).
- **Vezetői PIN:** első indításkor kötelező beállítani (legalább 4 számjegy), ezt a szerver is érvényesíti: amíg nincs PIN, a vezetői végpontok 403-at adnak, és csak a PIN megadása engedett. A PIN hash-elve tárolódik, 5 hibás próba után az IP-t 60 mp-re zárolja (majd duplázódva, legfeljebb 15 percre). A Beállításokban kikapcsolható.
- PIN kell: termékek módosítása/törlése, beállítások, havi napló letöltése és újraépítése, egyedi matrica nyomtatása.

### HTTPS (alapértelmezett)
A kamera és a Web Bluetooth telefonon csak HTTPS-en vagy `localhost` címen működik, ezért a `python run.py` **alapból HTTPS-en indul**. Sima HTTP: `python run.py --http`; ha a szervert csak ezen a gépen használod (`--host 127.0.0.1`), HTTP az alap. Kézi (újra)generálás: `python make_cert.py`.

**Kétszintű, névkorlátozott tanúsítvány** (`certs/` mappa):
- **Helyi CA** (`ca.pem` + `ca-key.pem`): egyszer készül, 5 évig érvényes, és `path_length=0` meg **NameConstraints** korlátozza: csak a magánhálózati IP-címekre (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `127.0.0.0/8`, `169.254.0.0/16`) és a `localhost` / `.local` nevekre állíthat ki tanúsítványt. Ha valaki megszerzi a kulcsát, akkor sem tud vele például bankoldalt hamisítani: a telefon a névkorlátozáson kívüli nevekre nem fogadja el. Ezt a CA-t kell a telefonra telepíteni.
- **Szervertanúsítvány** (`cert.pem` + `key.pem`): a CA írja alá, nem CA (`ca=False`), csak szerverhitelesítésre jó, **397 napig** érvényes (az iOS ennél hosszabbat nem fogad el). IP-cím változásakor vagy lejárat előtt 30 nappal **csak ez** készül újra, a CA ujjlenyomata nem változik, a telefonon nincs teendő.
- A kulcsfájlok Linuxon/macOS-en `chmod 600` jogosultságúak; a telepített Windows-os változatban a `%LOCALAPPDATA%\FrostToShelf\certs` alatt vannak. A `/api/cert` csak a CA nyilvános tanúsítványát (`ca.pem`) adja, kulcsot soha.

**Frissítés a régi (1.2.x) tanúsítványról:** a régi tanúsítvány korlátlan gyökértanúsítvány volt (`ca=True`, névkorlátozás nélkül). Az új verzió első indításakor a szerver ezt a `certs/old/` mappába teszi, létrehozza az új CA-t és szervertanúsítványt, és a konzolra kiírja: „A korábbi tanúsítványt távolítsd el a telefonokról, és telepítsd az újat.” A régi tanúsítvány **eltávolítása a telefonról:**
- Android: Beállítások → Biztonság → Titkosítás és hitelesítő adatok → Megbízható hitelesítő adatok → **Felhasználó** fül → a régi „fresh-corner.local” tanúsítvány → Eltávolítás (a menü neve gyártónként kicsit eltér).
- iPhone: Beállítások → Általános → **VPN és eszközkezelés** → a régi profil → Profil törlése; majd Általános → Névjegy → Tanúsítványbizalmi beállítások, és ott kapcsold ki a régit.

**iPhone főképernyőre:** Safarival nyisd meg az app címét, koppints a Megosztás gombra (négyzet felfelé nyíllal), majd **Hozzáadás a Főképernyőhöz**. Így külön ikonról, címsor nélkül, teljes képernyőn indul. A kamera az iPhone-on csak megbízott HTTPS-tanúsítvánnyal működik a főképernyős módban is. A Bluetooth-nyomtatás iPhone-on nem érhető el Safariban (Bluefy kell hozzá).

**Egyszeri lépés telefononként:** az első megnyitáskor a böngésző figyelmeztet, koppints a **Speciális → Tovább a (cím) oldalra** gombra. A figyelmeztetést véglegesen megszünteted, ha a Beállítások → „Megnyitás telefonon” alatt letöltöd a CA-tanúsítványt (`/api/cert`), és telepíted: Android: Beállítások → Biztonság → Titkosítás és hitelesítő adatok → Tanúsítvány telepítése → **CA-tanúsítvány**; iPhone: megnyitás után Beállítások → Letöltött profil → Telepítés, majd Beállítások → Általános → Névjegy → Tanúsítványbizalmi beállítások → bekapcsolás.

## Termékek a papír napló szerint

`python seed_real_products.py` egyszer felveszi a papír „Felengedési napló” termékeit (3 pizza wrap: +8 óra, 10 nap; 5 Bóly grillkolbász: +12 óra, 4 nap; hot dog kifli sima, XXL hot dog kifli, grill csíkos panini: +1 óra, 48 óra). Előtte biztonsági másolat készül a `data/` mappában, a már meglévő termékekhez nem nyúl. Egy terméknél több vonalkód is lehet (pl. karton és darab): szóközzel vagy vesszővel elválasztva a Vonalkód mezőben.

## Megnyitás telefonról (QR)

A Beállítások alján a „Megnyitás telefonon” kártya a szerver helyi hálózati címét mutatja QR-kódként. A telefon kamerájával beolvasva megnyílik az app (ugyanazon a Wi-Fi-n). A kód a böngészőben készül, internet nem kell hozzá; a QR-könyvtár a `static/vendor/` mappában van (MIT). Ha több hálózati kártya van, a kód az elsőt kódolja, a többi címet szövegként is kiírja.

## Frissítés

Új verzió telepítése után a felület magától jelzi a változást („Új verzió érhető el” sáv). **Ennél a frissítésnél egyszer** viszont minden tableten és telefonon kényszerített újratöltés kell, mert a régi verzió még a `no-cache` fejléc nélkül került a böngésző gyorsítótárába, és az ilyen gépeken a régi JS fut (a frissítési sáv sem jelenik meg):

- **Android Chrome:** menü → Beállítások → Adatvédelem és biztonság → Böngészési adatok törlése → csak a „Gyorsítótárazott képek és fájlok” → Törlés.
- **Asztali gép:** Ctrl+Shift+R.

Ezután a további frissítéseket a felület jelzi.

## Nyomtatás (Beállítások → Nyomtatás)

**A4 matricalap (csak teszthez, amíg nincs címkenyomtató):** a „Csatlakozás módja” legyen „A4 matricalap”, és add meg az oszlopok és sorok számát (alap: 3×8). A mentés a böngésző nyomtatási ablakát nyitja meg, a matricák rácsban, A4-es lapon vannak (a nyomtatási ablakban a „Méretezés: 100%” / „Margó: nincs” legyen). A program megjegyzi a következő szabad helyet, így részben használt lapot is újra be lehet tenni; a Beállításokban az „Új lap” gomb újrakezdi az elsőtől. A hely böngészőnként tárolódik.

| Mód | Mikor használd |
| --- | --- |
| **Bluetooth a böngészőből** | Androidos telefon vagy tablet Chrome-mal (iPhone-on a Bluefy böngésző). Koppints a fejléc piros **Csatlakozás** gombjára. |
| **USB-kábel a szerver géphez** | A B1 USB-n csatlakozik a pultnál álló PC-hez vagy Pi-hez. Válaszd ki a soros portot (Windowson `COMx`, Linuxon `/dev/ttyACM0`). |
| **Bluetooth a szerver gépről** | A szerver gép maga csatlakozik a B1-hez Bluetooth-on (`bleak`). |
| **Nincs nyomtatás** | Csak napló készül. |

A matricát minden módban a böngésző rajzolja meg (az előnézet pontosan az, ami kinyomtatódik). Szerveroldali módban a szerver csak továbbítja a nyomtatónak.

Ha a matrica elcsúszik vagy fejjel lefelé jön ki, használd a „Középre igazítás a nyomtatófejen”, a „Fejjel lefelé (180°)” és a „Nyomtatási sötétség” beállításokat.

## API

| Végpont | Leírás |
| --- | --- |
| `GET /api/products` | Termékek (`?quick=true`: csak gyorsgombok) |
| `POST /api/products` | Új termék |
| `PUT /api/products/{id}` | Termék módosítása (admin) |
| `DELETE /api/products/{id}` | Termék törlése (admin). A naplóbejegyzések megmaradnak. |
| `POST /api/parse-barcode` | Vonalkód elemzése, a termék és a GS1 lejárat kinyerése |
| `POST /api/thaw/preview` | Kiszámolt idők és matrica-előnézet mentés nélkül (`factory_expiry` megadható) |
| `POST /api/thaw` | Kiolvasztás rögzítése: adatbázis, Word/Excel napló, matrica sorai, visszavonási kód (`undo_token`) |
| `GET /api/logs/today`, `GET /api/logs?day=ÉÉÉÉ-HH-NN` | Napi lista |
| `POST /api/logs/{id}/undo` | Visszavonás: 10 percig a rögzítő eszközről (`token`), vezetői PIN-nel később is; `reason`: az oka |
| `POST /api/logs/{id}/close`, `/reopen`, `/waste` | Lezárás, visszanyitás (10 percen túl PIN kell), selejt |
| `GET /api/logs/{id}/events` | Egy tétel módosításai |
| `POST /api/logs/{id}/note` | Megjegyzés / javítás a tételhez (admin) |
| `GET /api/audit?day=ÉÉÉÉ-HH-NN` | A nap módosításai |
| `GET /api/export-docx`, `GET /api/export-xlsx` | Havi napló letöltése (`?month=ÉÉÉÉ-HH&template=…`) |
| `POST /api/documents/rebuild` | Havi napló újraépítése a sablonból és az adatbázisból (admin) |
| `POST /api/templates` | Sablon feltöltése (admin) |
| `GET/PUT /api/settings`, `POST/DELETE /api/logo` | Beállítások és logó |
| `POST /api/print-image`, `POST /api/print-a4` | Matrica nyomtatása; csak naplózott tartalomra (`log_id` vagy `custom_print_id`), különben 400 |

Interaktív dokumentáció: http://localhost:8000/docs

## Fejlesztés

```sh
pip install -r requirements.txt
pytest
```

Mappák: `app/` (backend), `static/` (frontend), `templates/` (sablonok), `data/` (SQLite adatbázis és logó), `output/` (havi naplók). A `data/` és `output/` mappák nem kerülnek a gitbe. **Ezekről rendszeresen készíts biztonsági mentést.**

## Lejárat beolvasása kamerával

A megerősítő képernyőn a gyári lejárat mellett a kamera gombbal a csomagolásra nyomtatott dátumot is beolvashatod (offline szövegfelismerés, `static/vendor/tesseract/`, Apache-2.0). Az eredmény csak javaslat: mentés előtt a **Jó** gombbal meg kell erősíteni. Ha a vonalkód beolvasásakor a dátum is látszott, a program magától javasolja.
A kamera gyenge fényben vakut kapcsol (ahol a böngésző engedi; iPhone-on nincs), az életlen képkockákat kihagyja, és ahol lehet, éles állóképet kér a kamerától.

## Napló: oszlopok, csoportok, mentések

- **Mentések:** minden újraépítés előtt másolat készül a `backup` mappába. Fájlnevenként a legutóbbi 30 példány marad, a 90 napnál régebbiek törlődnek (a törölt papírok `_torolt` fájljai nem).
- **Új oszlopok** a `config.json` → `documents.columns` listájában kapcsolhatók be (az alapértelmezett lista nem változott): `waste_qty` (Selejt db), `log_prefix` (Jel, a termék betűjele a mentés pillanatában), `status` (Állapot: Pulton / Elfogyott / Kidobva / Visszavonva), `note` (Megjegyzés). Például: `"columns": ["thaw_code", "log_prefix", "product_name", "factory_expiry", "removed_at", "thawed_at", "consume_until", "waste_qty", "status"]`. Az Excel `column_letters` listát is bővítsd.
- **Napló-csoport szerinti fájl:** `"document_per_log_group": true` esetén a havi fájl neve tartalmazza a csoportot (pl. `haccp_wrap_2026_12.docx`). Alapból `false`. A napló-csoport szabad szöveg (legfeljebb 40 karakter).

A papír napló adataihoz a termékeknél megadható a **Napló-csoport** és a **Betűjel**, a selejt darabszám utólag rögzíthető (`POST /api/logs/{id}/waste`). A havi Word/Excel napló kinézete nem változott.

## Olvasás és nyomtatás a szerver gépén

A telefon csak vékony kliens: a kamera képét a szerverre küldi (`/api/scan`), ott a **zxing-cpp** olvassa a vonalkódot, a **RapidOCR** a lejáratot (mindkettő `pip install -r requirements.txt`, internet nélkül fut). Ha a szerver nem éri el ezeket, a telefon a böngészőbe épített (lassabb) olvasóra esik vissza.
A nyomtatás is a gépen történik: az A4 lapot a szerver állítja össze és küldi az alapértelmezett nyomtatóra (`/api/print-a4`), a matricát az USB / szerver-Bluetooth nyomtatja. Telefonról a „Bluetooth” mód is a szerver Bluetooth-ját használja.
