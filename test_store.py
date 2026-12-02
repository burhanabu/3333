import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openpyxl import Workbook

from mydesk import cells
from mydesk.security import Crypto, DecryptionError, PinManager
from mydesk.store import StoreError, WorkbookStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.crypto = Crypto(self.dir)
        self.store = WorkbookStore(self.dir, self.crypto)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_pin(self):
        pm = PinManager(self.dir)
        self.assertFalse(pm.is_set())
        pm.set_pin("4821")
        self.assertTrue(pm.is_set())
        self.assertTrue(pm.verify("4821"))
        self.assertFalse(pm.verify("1234"))
        self.assertNotIn(b"4821", (self.dir / "pin.json").read_bytes())

    def test_data_is_encrypted_at_rest(self):
        self.store.create_book("Very Secret Name")
        raw = (self.dir / "mydesk.db").read_bytes()
        self.assertNotIn(b"Very Secret Name", raw)
        self.assertNotIn(b"PK\x03\x04", raw)

    def test_roundtrip_and_reopen(self):
        info = self.store.create_book("Rashan Data")
        wb = self.store.load(info.id)
        wb.active["A1"] = "hello"
        wb.create_sheet("February")
        self.store.save(info.id, wb)
        again = WorkbookStore(self.dir, self.crypto)
        self.assertEqual(again.books()[0].name, "Rashan Data")
        self.assertEqual(again.get(info.id).sheets, ["Sheet1", "February"])
        self.assertEqual(again.load(info.id)["Sheet1"]["A1"].value, "hello")
        again.close()

    def test_100_workbooks_100_sheets(self):
        wb = Workbook()
        wb.active.title = "S1"
        for i in range(2, 101):
            wb.create_sheet(f"S{i}")
        for i in range(100):
            self.store.create_book(f"Book {i}", wb if i == 0 else None)
        self.assertEqual(len(self.store.books()), 100)
        self.assertEqual(len(self.store.get([b for b in self.store.books() if b.name == "Book 0"][0].id).sheets), 100)

    def test_names_unique_and_rename(self):
        a = self.store.create_book("A")
        with self.assertRaises(StoreError):
            self.store.create_book("a")
        self.store.rename_book(a.id, "B")
        self.assertEqual(WorkbookStore(self.dir, self.crypto).books()[0].name, "B")

    def test_delete(self):
        info = self.store.create_book("X")
        wb = self.store.load(info.id)
        wb.create_sheet("B")
        self.store.save(info.id, wb)
        self.store.delete_sheets(info.id, ["B"])
        self.assertEqual(self.store.get(info.id).sheets, ["Sheet1"])
        with self.assertRaises(StoreError):
            self.store.delete_sheets(info.id, ["Sheet1"])
        self.store.delete_books([info.id])
        self.assertEqual(self.store.books(), [])
        with self.assertRaises(StoreError):
            self.store.delete_books(["../../x"])

    def test_delete_all(self):
        for n in "ABC":
            self.store.create_book(n)
        self.assertEqual(self.store.delete_all(), (3, 3))
        self.assertEqual(self.store.books(), [])

    def test_wrong_key(self):
        self.store.create_book("K")
        other = tempfile.TemporaryDirectory()
        c2 = Crypto(Path(other.name))
        s2 = WorkbookStore(self.dir, c2)
        self.assertEqual(s2.books(), [])
        self.assertEqual(len(s2.problems), 1)
        s2.close()
        other.cleanup()

    def test_import_export(self):
        wb = Workbook()
        wb.active["A1"] = 5
        p = self.dir / "in.xlsx"
        wb.save(p)
        info = self.store.import_xlsx(p)
        out = self.dir / "out.xlsx"
        self.store.export_xlsx(self.store.load(info.id), out)
        self.assertTrue(out.exists())
        bad = self.dir / "bad.xlsx"
        bad.write_text("nope")
        with self.assertRaises(StoreError):
            self.store.import_xlsx(bad)

    def test_cells_csv_sort(self):
        self.assertEqual(cells.parse_input("42"), 42)
        self.assertEqual(cells.parse_input("0300123"), "0300123")
        ws = Workbook().active
        csvp = self.dir / "t.csv"
        csvp.write_text("name,amount\nعلی,10\nSara,2.5\nZed,\nAmy,7\n", encoding="utf-8")
        cells.import_csv_into(ws, csvp)
        cells.sort_rows(ws, 1, ascending=True)
        self.assertEqual([ws.cell(r, 2).value for r in range(2, 6)], [2.5, 7, 10, None])
        self.assertEqual(ws["A1"].value, "name")
        cells.sort_rows(ws, 1, ascending=False)
        self.assertEqual([ws.cell(r, 2).value for r in range(2, 6)], [10, 7, 2.5, None])
        cells.sort_rows(ws, 0, ascending=True)
        self.assertEqual(ws["A2"].value, "Amy")
        self.assertEqual(cells.find_cells(ws, "sara"), [(2, 0)])


if __name__ == "__main__":
    unittest.main()
