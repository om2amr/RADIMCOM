"""Every module that the program imports is in the list of the installer (CODE of installer/make_installer.py): one that is
missing there works on the development PC, but the installed RADIMCOM does not start."""
import ast
import glob
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class InstallerModules(unittest.TestCase):
    def test_all_imported_modules_are_packed(self):
        own = {os.path.basename(p)[:-3]: p for p in glob.glob(os.path.join(ROOT, "*.py"))}
        seen, todo = set(), ["launcher", "app"]
        while todo:
            name = todo.pop()
            if name in seen:
                continue
            seen.add(name)
            for n in ast.walk(ast.parse(read(own[name]))):
                names = [a.name for a in n.names] if isinstance(n, ast.Import) else \
                    [n.module] if isinstance(n, ast.ImportFrom) and n.module and not n.level else []
                todo += [x.split(".")[0] for x in names if x.split(".")[0] in own]
        self.assertGreater(len(seen), 50)
        packed = {n.value for n in ast.walk(ast.parse(read(os.path.join(ROOT, "installer", "make_installer.py"))))
                  if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        self.assertEqual(sorted(m for m in seen if m + ".py" not in packed), [])


if __name__ == "__main__":
    unittest.main()
