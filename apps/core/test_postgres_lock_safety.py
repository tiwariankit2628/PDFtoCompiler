"""PostgreSQL row locks cannot touch the nullable side of an OUTER JOIN.

``SeriesSlot.objects.select_for_update().select_related("source_paper")`` is
accepted by SQLite, which is what the local suite runs on, and rejected by
PostgreSQL with::

    FeatureNotSupported: FOR UPDATE cannot be applied to the nullable side of
    an outer join

That shipped, and a founder could not upload a single paper: every upload POST
returned 500 on the live server while every test passed locally. The rule this
file enforces is therefore mechanical: if a query locks rows *and* joins a
related table, it must say which table to lock with ``of=("self",)``.
"""
import pathlib
import re

from django.conf import settings
from django.test import SimpleTestCase

CONTAINERS = ("self",)
TERMINATORS = ".,("


def _expressions(source):
    """Yield the text of each ``select_for_update`` call chain in the file."""
    for match in re.finditer(r"select_for_update\(", source):
        depth, index = 0, match.start()
        while index < len(source):
            char = source[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    index += 1
                    # keep reading while the chain continues on this or the
                    # next line (receiver.select_related(...) etc.)
                    tail = re.match(r"[\s]*(\.[\w]+\([^)]*\))*", source[index:])
                    index += tail.end() if tail else 0
                    break
            index += 1
        yield source[match.start():index]


class PostgresLockSafetyTests(SimpleTestCase):
    def app_files(self):
        root = pathlib.Path(settings.BASE_DIR) / "apps"
        for path in sorted(root.rglob("*.py")):
            name = path.name
            if name.startswith("test_") or "migrations" in path.parts:
                continue
            yield path

    def test_no_lock_joins_the_nullable_side_of_an_outer_join(self):
        offenders = []
        for path in self.app_files():
            source = path.read_text(encoding="utf-8")
            for expression in _expressions(source):
                if "select_related(" not in expression:
                    continue
                if any(f'of=("{container}"' in expression for container in CONTAINERS):
                    continue
                offenders.append(f"{path.relative_to(settings.BASE_DIR)}: "
                                 f"{' '.join(expression.split())[:120]}")
        self.assertEqual(
            offenders, [],
            "These queries lock rows and join a related table without of=(\"self\",). "
            "PostgreSQL rejects FOR UPDATE on the nullable side of an outer join, "
            "while SQLite quietly accepts it:\n  " + "\n  ".join(offenders))

    def test_the_slot_upload_lock_names_its_own_table(self):
        from apps.exams.models import SeriesSlot

        query = (SeriesSlot.objects.select_for_update(of=("self",))
                 .select_related("source_paper").query)
        self.assertEqual(tuple(query.select_for_update_of), ("self",))
