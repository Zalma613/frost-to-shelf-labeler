# Sablonok

Ide kerülnek a hivatalos HACCP-sablonok (az Admin → Beállítások felületről is feltölthetők):

- `haccp_sablon.docx` – alapértelmezett Word sablon
- `haccp_sablon.xlsx` – alapértelmezett Excel sablon
- opcionálisan termékenként külön sablon, pl. `kifli.xlsx` (a terméknél „Külön Word/Excel sablon” = `kifli`)

Ha nincs saját sablon, az első mentéskor automatikusan készül egy egyszerű 6 oszlopos alapsablon.

A kitöltés helye a `config.json` → `documents` részben állítható:

| Beállítás | Jelentés |
| --- | --- |
| `columns` | Az oszlopok sorrendje. Lehetséges értékek: `thaw_code`, `product_name`, `category`, `barcode`, `factory_expiry`, `removed_at`, `thawed_at`, `consume_until`, `quantity`, `note` (visszavonás és megjegyzés; ha nincs ilyen oszlop, a termék neve mellé kerül). `null` = kihagyott oszlop (pl. aláírás). |
| `docx.table_index` | Hányadik táblázatba írjon (0 = első). |
| `docx.header_rows` | Fejlécsorok száma a táblázat tetején. |
| `docx.fill_empty_rows` | Ha a sablonban vannak előre megrajzolt üres sorok, először azokat tölti ki, utána új sort fűz hozzá. |
| `xlsx.start_row` | Az első adatsor száma. |
| `xlsx.first_column` / `xlsx.column_letters` | Kezdő oszlop, vagy oszloponként megadott betűk, pl. `["A","C","D","E","F","G"]`. |
| `xlsx.sheet_by_category` | Ha van a termék kategóriájával azonos nevű munkalap (pl. `Kifli`), oda ír. |
| `xlsx.real_dates` | Valódi Excel dátumként írja a dátumokat (rendezhető), `false` esetén szövegként. |

Sablon cseréje után az Napló fülön a **Havi napló újraépítése** gombbal az aktuális hónap fájlja az új sablonnal újragenerálható az adatbázisból.
