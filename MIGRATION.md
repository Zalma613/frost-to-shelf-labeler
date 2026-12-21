# Átvitel a git-repóba (kézi lépés)

A futó példány (`...\frost-to-shelf-pr2\frost-to-shelf-labeler-claude-project-thread-uzx4ug\`) tartalma a `claude/project-thread-uzx4ug` ágról való, a `Kiolvaszt és automatizál` repó pedig régebbi. Az átvitelt a tulajdonos végzi:

1. A régi repóban: `git status`, minden saját változtatást commitolj vagy mentsd el.
2. Hozz létre egy ágat: `git switch -c ui-ujratervezes`.
3. Másold át a pr2 mappa tartalmát a repóba, **de hagyd ki**: `data/`, `output/`, `certs/`, `.venv/`, `templates/*.docx|xlsx` (ezek a saját adataid és sablonjaid).
4. Ellenőrizd, hogy bekerült a `static/vendor/html5-qrcode.min.js` (a kamerás olvasás tartalék megoldása ezt használja, a régi repóból hiányzik).
5. `python -m pytest -q` legyen zöld, majd indítsd el: `python run.py`.
6. Az első indításkor az adatbázis magától migrál (új oszlopok, a régi PIN hash-re cserélődik). A régi naplósorok megmaradnak. Az első indítás előtt készíts másolatot a `data/fresh_corner.db` fájlról.
7. Commit és push.
8. **Egyszeri kényszerített újratöltés** minden tableten és telefonon (Android Chrome: menü → Beállítások → Adatvédelem → Böngészési adatok törlése → gyorsítótárazott képek és fájlok; asztali gépen Ctrl+Shift+R). Enélkül a régi JS futhat tovább, és a frissítési sáv sem jelenik meg. Utána a frissítéseket a felület magától jelzi.

Egyszerűbb út: a GitHub-ág (`zalma613/frost-to-shelf-labeler`, `claude/project-thread-uzx4ug`) klónozása, majd a `data/`, `output/` és `templates/` mappák átmásolása.
