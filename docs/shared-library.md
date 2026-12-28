# One library on every computer

**Why:** the PC and the Mac both run the app. Aditya does not want to maintain two libraries.

**Approaches:** (1) the X4 carries the library: no account, computers never need to be on together, but each one catches up only when it syncs.
(2) A cloud folder: needs the same service everywhere and can make conflicting copies. (3) Computer to computer: both must be on. **Picked: 1.**

**How:** a list, `send-to-x4-<random>.json`, sits in the X4's top folder (the reader does not show it). Each sync:
1. reads the list and joins it with this computer's own (`shared.join`), 2. makes this computer match: get missing books and pictures from the X4,
take over edits, marks and removals, 3. syncs books and pictures as before, 4. writes the joined list as a new file, then deletes the old one.

**Rules**
- Nothing that exists on only one computer is ever dropped: extra books go to the other one.
- The newest change of a book's details, its mark, a picture or the sleep mode wins. Details and mark count separately.
- A removed book disappears from every app and stays away. Its file stays on the X4.
- The same book added on both computers becomes one, unless it was added with "Add anyway".
- An EPUB put on the X4 some other way is added to the app. It keeps its place, unless it is outside a book folder.
- Ids come from the file's path (books) or content (pictures), so they are the same on every computer.
