import re
import unittest
from pathlib import Path


class HistorySchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = (Path(__file__).parent / "migrations" / "001_initial_history_schema.sql").read_text(encoding="utf-8")
        cls.database_source = (Path(__file__).parent / "database.py").read_text(encoding="utf-8")

    def table_body(self, table):
        match = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\)", self.schema, re.S | re.I)
        self.assertIsNotNone(match, f"Missing table {table}")
        return match.group(1).lower()

    def test_schema_covers_every_database_query(self):
        for table, columns in {
            "sensor_history": ("id", "timestamp", "temperature", "humidity", "moisture"),
            "device_history": ("id", "timestamp", "online", "fan", "ventilation_fan", "peltier", "pump", "humidifier", "grow_light"),
            "command_history": ("id", "timestamp", "device", "action", "duration", "source"),
        }.items():
            body = self.table_body(table)
            for column in columns:
                self.assertRegex(body, rf"(?m)^\s*`?{column}`?\s")
                self.assertIn(column, self.database_source)

    def test_generated_defaults_and_history_indexes_are_present(self):
        self.assertEqual(self.schema.lower().count("auto_increment"), 3)
        self.assertEqual(self.schema.lower().count("default current_timestamp(3)"), 3)
        self.assertEqual(self.schema.lower().count("primary key (id)"), 3)
        for table in ("sensor", "device", "command"):
            self.assertIn(f"ix_{table}_history_timestamp", self.schema)
        self.assertIn("duration int unsigned null default null", self.schema.lower())


if __name__ == "__main__":
    unittest.main()
