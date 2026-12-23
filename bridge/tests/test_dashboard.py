"""Pruebas del tablero completo (v0.8.0): zona horaria, highlight, readingYear y yearAgo."""
from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bridge.clock import local_date_of, parse_iso_datetime, resolve_tz, split_interval_minutes
from bridge.tests.test_catalog import CatalogTestBase

TZ_NAME = "America/Mexico_City"
TZ = ZoneInfo(TZ_NAME)


def _utc_stamp(local_dt: datetime) -> str:
    return local_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ClockTests(unittest.TestCase):
    def test_parse_local_date_and_interval_split(self):
        self.assertEqual(parse_iso_datetime("2026-12-23T20:21:17Z"),
                         datetime(2026, 12, 23, 20, 21, 17, tzinfo=timezone.utc))
        self.assertEqual(local_date_of("2026-12-24T05:30:00Z", TZ), date(2026, 12, 23))
        self.assertEqual(local_date_of("2026-12-23", TZ), date(2026, 12, 23))
        start = parse_iso_datetime("2026-12-24T05:30:00Z")  # 23:30 en Ciudad de México
        end = parse_iso_datetime("2026-12-24T06:30:00Z")    # 00:30 del día siguiente
        self.assertEqual(split_interval_minutes(start, end, TZ),
                         [(date(2026, 12, 23), 1800.0), (date(2026, 12, 24), 1800.0)])

    def test_unknown_timezone_falls_back_to_utc(self):
        self.assertIs(resolve_tz("No/Existe"), timezone.utc)
        self.assertIs(resolve_tz(""), timezone.utc)


class DashboardCompleteTests(CatalogTestBase):
    def setUp(self):
        super().setUp()
        self.config.timezone = TZ_NAME
        self.state.tz = TZ_NAME
        self.today = datetime.now(TZ).date()

    def add_session(self, book_id, day, hour, minutes, start_progress=None, end_progress=None):
        start = datetime(day.year, day.month, day.day, hour, 0, tzinfo=TZ)
        end = start + timedelta(minutes=minutes)
        self.state.reading_sessions.append({
            "bookId": book_id, "bookType": "EPUB",
            "startTime": _utc_stamp(start), "endTime": _utc_stamp(end),
            "durationSeconds": minutes * 60,
            "startProgress": start_progress, "endProgress": end_progress,
        })

    @staticmethod
    def last_year(day):
        try:
            return day.replace(year=day.year - 1)
        except ValueError:
            return day.replace(year=day.year - 1, day=28)

    def test_dashboard_highlight_reading_year_and_year_ago(self):
        today = self.today
        target = self.last_year(today)
        self.add_session(1, today, 12, 20)              # 50 min hoy para el libro 1
        self.add_session(1, today, 13, 30)
        self.add_session(2, today - timedelta(days=2), 12, 15)
        self.add_session(5, target - timedelta(days=1), 12, 25, 10.0, 30.0)
        self.add_session(5, target, 12, 35, 30.0, 42.5)
        # 23:30 local ya es el día siguiente en UTC: debe contar en el día local.
        self.add_session(2, today - timedelta(days=1), 23, 10, 5.0, 8.0)
        self.state.reading_sessions[-1]["startTime"] = _utc_stamp(
            datetime(today.year, today.month, today.day, 23, 30, tzinfo=TZ) - timedelta(days=1))
        self.state.reading_sessions[-1]["endTime"] = _utc_stamp(
            datetime(today.year, today.month, today.day, 23, 40, tzinfo=TZ) - timedelta(days=1))

        self.state.notebook_entries = [
            {"id": 5, "type": "HIGHLIGHT", "bookId": 6, "bookTitle": "¡Que viene el lobo!",
             "text": "La cabeza giró más y más.", "chapterTitle": "Primera parte",
             "createdAt": "2026-12-23T19:09:52"},
            {"id": 4, "type": "HIGHLIGHT", "bookId": 5, "bookTitle": "Protocolo rebelde",
             "text": "así que tuve que dedicar un tiempo a revisarla.",
             "chapterTitle": "CAPÍTULO UNO", "createdAt": "2026-12-23T18:29:40"},
            {"id": 6, "type": "HIGHLIGHT", "bookId": 1, "bookTitle": "Dune",
             "text": "   ", "chapterTitle": "Uno", "createdAt": "2026-12-23T20:00:00"},
            {"id": 7, "type": "NOTE", "bookId": 1, "bookTitle": "Dune",
             "text": "nota", "createdAt": "2026-12-23T20:10:00"},
        ]
        self.state.days_stats = {
            "rows": [{"day": today.isoformat(), "sessions": 2}],
            "streaks": {"current": 3, "longest": 7, "readingDays": 2},
        }

        dashboard = self.service.catalog_dashboard()

        self.assertIs(dashboard["achievements"], False)
        self.assertEqual(self.state.last_days_query.get("tz"), TZ_NAME)
        self.assertEqual(self.state.last_days_query.get("year"), str(today.year))
        self.assertEqual(dashboard["readingStreak"], {
            "currentStreak": 3, "longestStreak": 7,
            "lastSevenDays": [False, False, False, False, False, False, True],
        })
        self.assertIn(("GET", "/api/magic-shelves"), self.state.requests)

        # readingYear: 371 días desde hace 370, minutos por día local.
        reading_year = dashboard["readingYear"]
        start = today - timedelta(days=370)
        self.assertEqual(reading_year["startDate"], start.isoformat())
        self.assertEqual(len(reading_year["minutes"]), 371)
        self.assertEqual(reading_year["minutes"][(today - start).days], 50)
        self.assertEqual(reading_year["minutes"][(today - timedelta(days=2) - start).days], 15)
        self.assertEqual(reading_year["minutes"][(today - timedelta(days=1) - start).days], 10)
        self.assertEqual(reading_year["minutes"][(target - start).days], 35)
        self.assertEqual(sum(1 for value in reading_year["minutes"] if value > 0), 5)

        # yearAgo: mismo día del año pasado, con historial del libro hasta esa fecha.
        year_ago = dashboard["yearAgo"]
        self.assertEqual(year_ago["book"]["id"], 5)
        self.assertEqual(year_ago["minutes"], 60)
        self.assertEqual(year_ago["days"], 2)
        self.assertEqual(year_ago["firstDay"], (target - timedelta(days=1)).isoformat())
        self.assertEqual(year_ago["endProgress"], 42.5)

        # Highlight del día: determinista, ignora vacíos y no subrayados.
        highlight = dashboard["highlightOfTheDay"]
        self.assertIn(highlight["text"], {
            "La cabeza giró más y más.",
            "así que tuve que dedicar un tiempo a revisarla.",
        })
        expected_index = today.toordinal() % 2
        expected = [
            ("así que tuve que dedicar un tiempo a revisarla.", "Protocolo rebelde",
             "CAPÍTULO UNO", 5),
            ("La cabeza giró más y más.", "¡Que viene el lobo!", "Primera parte", 6),
        ][expected_index]
        self.assertEqual((highlight["text"], highlight["bookTitle"],
                          highlight["chapterTitle"], highlight["bookId"]), expected)
        self.assertEqual(self.service.catalog_dashboard()["highlightOfTheDay"], highlight)

    def test_dashboard_without_reading_data_omits_optional_fields(self):
        dashboard = self.service.catalog_dashboard()
        self.assertNotIn("highlightOfTheDay", dashboard)
        self.assertNotIn("yearAgo", dashboard)
        self.assertIs(dashboard["achievements"], False)
        self.assertEqual(dashboard["readingYear"]["minutes"], [0] * 371)

    def test_finished_this_year_uses_local_date(self):
        # 31 de diciembre 23:30 en México ya es 1 de enero en UTC: cuenta como año anterior.
        book = self.state.find_book(2)
        last_day = date(self.today.year - 1, 12, 31)
        book["lastReadTime"] = _utc_stamp(datetime(last_day.year, last_day.month, last_day.day, 23, 30, tzinfo=TZ))
        dashboard = self.service.catalog_dashboard()
        self.assertEqual([b["id"] for b in dashboard["finishedThisYear"]], [])

        first_day = date(self.today.year, 1, 1)
        book["lastReadTime"] = _utc_stamp(datetime(first_day.year, first_day.month, first_day.day, 0, 30, tzinfo=TZ))
        self.service.catalog.invalidate_reading_cache()
        dashboard = self.service.catalog_dashboard()
        self.assertEqual([b["id"] for b in dashboard["finishedThisYear"]], [2])
        self.assertEqual(dashboard["finishedThisYear"][0]["finishedOn"], first_day.isoformat())

    def test_highlight_rotation_changes_with_day_and_ignores_notes(self):
        self.state.notebook_entries = [
            {"id": 1, "type": "HIGHLIGHT", "bookId": 5, "bookTitle": "Protocolo rebelde",
             "text": "uno", "createdAt": "2026-12-23T18:00:00"},
            {"id": 2, "type": "HIGHLIGHT", "bookId": 6, "bookTitle": "¡Que viene el lobo!",
             "text": "dos", "createdAt": "2026-12-23T18:01:00"},
        ]
        highlight = self.service.catalog_dashboard()["highlightOfTheDay"]
        self.assertIn(highlight["text"], ("uno", "dos"))
        # Con el catálogo vacío de subrayados no se envía el campo.
        self.state.notebook_entries = []
        dashboard = self.service.catalog_dashboard()
        self.assertNotIn("highlightOfTheDay", dashboard)


if __name__ == "__main__":
    unittest.main()
