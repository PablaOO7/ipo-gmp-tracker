import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import collector.collect as collect_module
from collector.collect import inspect_source
from collector.schema import normalize_record, validate_dataset
from collector.source_ipowatch import _parse_gmp_history, extract_records


class CollectorTests(unittest.TestCase):
    @patch("collector.collect.requests.get")
    def test_inspects_page_title_and_tables(self, mock_get):
        response = Mock()
        response.status_code = 200
        response.text = """
        <html>
          <head><title>IPO Watch</title></head>
          <body>
            <table>
              <tr><th>IPO</th><th>GMP</th></tr>
              <tr><td>Example</td><td>Not a real quote</td></tr>
            </table>
          </body>
        </html>
        """
        response.raise_for_status.return_value = None
        response.headers = {"content-type": "text/html; charset=utf-8"}
        mock_get.return_value = response

        result = inspect_source()

        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["page_title"], "IPO Watch")
        self.assertEqual(result["table_count"], 1)
        self.assertTrue(result["gmp_text_detected"])

    @patch("collector.collect.requests.get")
    def test_source_http_error_is_not_silenced(self, mock_get):
        response = Mock()
        response.raise_for_status.side_effect = RuntimeError("HTTP error")
        mock_get.return_value = response

        with self.assertRaises(RuntimeError):
            inspect_source()

    def test_schema_normalizes_valid_record(self):
        record = {
            "id": "example-ipo",
            "company": "Example IPO",
            "category": "sme",
            "status": "open",
            "issuePriceLow": 100,
            "issuePriceHigh": 110,
            "gmp": None,
            "gmpPercent": None,
            "gmpHistory": [],
            "openDate": "2026-11-01",
            "closeDate": "2026-11-07",
            "allotmentDate": None,
            "listingDate": "2026-11-10",
        }
        result = normalize_record(record)
        self.assertEqual(result["category"], "SME")
        self.assertEqual(result["status"], "Open")
        self.assertEqual(result["issuePriceLow"], 100)

    def test_schema_rejects_invalid_category(self):
        record = {
            "id": "bad-ipo",
            "company": "Bad IPO",
            "category": "junk",
            "status": "Upcoming",
            "issuePriceLow": 90,
            "issuePriceHigh": 100,
            "gmp": None,
            "gmpPercent": None,
            "gmpHistory": [],
            "openDate": "2026-11-01",
        }
        with self.assertRaises(ValueError):
            normalize_record(record)

    def test_validate_dataset_accepts_list(self):
        dataset = {
            "source": "https://ipowatch.in/",
            "updated_at": None,
            "data_state": "awaiting_first_successful_collection",
            "demo": False,
            "ipos": [{
                "id": "ipo-1",
                "company": "Example IPO",
                "category": "Mainboard",
                "status": "Upcoming",
                "issuePriceLow": 80,
                "issuePriceHigh": 90,
                "gmp": None,
                "gmpPercent": None,
                "gmpHistory": [],
                "openDate": "2026-11-01",
                "closeDate": "2026-11-04",
                "allotmentDate": None,
                "listingDate": "2026-11-10",
            }],
        }
        result = validate_dataset(dataset)
        self.assertEqual(result["ipos"][0]["id"], "ipo-1")

    def test_extract_records_parses_current_gmp_table(self):
        html = """
        <html>
          <body>
            <h2>Current Mainboard IPO GMP</h2>
            <table>
              <tr><th>Company</th><th>GMP</th><th>Potential</th><th>Issue Price</th><th>Expected Listing</th><th>Open/Close</th></tr>
              <tr><td><a href="/bombay-coated-special-steels-ipo-gmp-today/">Bombay Coated and Special Steels Upcoming</a></td><td>₹8</td><td>🟢</td><td>₹82</td><td>₹90 (6.10%)</td><td>29-2 Nov</td></tr>
              <tr><td>M.K.Sons Fine Jewels Upcoming</td><td>₹8</td><td>🟢</td><td>₹162</td><td>₹170 (4.94%)</td><td>28-30 Oct</td></tr>
            </table>
            <h2>Latest Mainboard IPO</h2>
            <table>
              <tr><th>Company</th><th>Dates</th><th>Issue Size</th></tr>
              <tr><td>Bombay Coated and Special Steels</td><td>29-2 November</td><td>₹183.06 Cr.</td></tr>
            </table>
            <h2>Current SME IPO GMP</h2>
            <table>
              <tr><td>Antala Industries Upcoming</td><td>₹0</td><td>🟡</td><td>₹67</td><td>₹67 (0.00%)</td><td>29-2 Nov</td></tr>
            </table>
          </body>
        </html>
        """
        records = extract_records(html=html)
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]["company"], "Bombay Coated and Special Steels")
        self.assertEqual(records[0]["category"], "Mainboard")
        self.assertEqual(records[0]["status"], "Upcoming")
        self.assertEqual(records[0]["gmp"], 8)
        self.assertEqual(records[0]["issuePriceLow"], 82)
        self.assertEqual(records[0]["issuePriceHigh"], 82)
        self.assertEqual(records[0]["openDate"], "2026-10-29")
        self.assertEqual(records[0]["closeDate"], "2026-11-02")
        self.assertEqual(records[0]["issueSizeCr"], 183.06)
        self.assertEqual(records[0]["sourceUrl"], "https://ipowatch.in/bombay-coated-special-steels-ipo-gmp-today/")
        self.assertEqual(records[2]["category"], "SME")

    def test_parse_detail_page_gmp_history(self):
        html = """
        <table>
          <tr><th>Date</th><th>IPO GMP</th><th>GMP Trend</th><th>Gain</th><th>Last Updated</th></tr>
          <tr><td>27 October</td><td>₹9</td><td>🟢</td><td>10.98%</td><td>17:06</td></tr>
          <tr><td>26 October</td><td>₹8</td><td>🟢</td><td>6.10%</td><td>17:20</td></tr>
          <tr><td>24 October</td><td>₹8</td><td>🟢</td><td>6.10%</td><td>17:19</td></tr>
        </table>
        """
        history = _parse_gmp_history(html)
        self.assertEqual(
            history,
            [
            {"date": "2026-10-24", "value": 8.0},
            {"date": "2026-10-26", "value": 8.0},
            {"date": "2026-10-27", "value": 9.0},
            ],
        )

    @patch("collector.collect.requests.get")
    def test_main_skips_network_pull_when_paused(self, mock_get):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            data_dir = tmp_path / "data"
            data_dir.mkdir()
            status_file = data_dir / "status.json"
            status_file.write_text(json.dumps({
                "state": "failed",
                "status": "failed",
                "last_success_at": "2026-11-06T11:17:44+00:00",
                "lastSuccessUtc": "2026-11-06T11:17:44+00:00",
            }), encoding="utf-8")

            with (
                patch.object(collect_module, "DATA_DIR", data_dir),
                patch.object(collect_module, "HISTORY_DIR", data_dir / "history"),
                patch.object(collect_module, "STATUS_FILE", status_file),
                patch.object(collect_module, "IPOS_FILE", data_dir / "ipos.json"),
                patch.object(collect_module, "INSPECTION_FILE", data_dir / "source-inspection.json"),
                patch.dict(os.environ, {}, clear=False),
            ):
                os.environ.pop("IPO_COLLECTION_ENABLED", None)
                exit_code = collect_module.main()

            self.assertEqual(exit_code, 0)
            mock_get.assert_not_called()
            saved = json.loads(status_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["state"], "paused")
            self.assertEqual(saved["status"], "paused")
            self.assertEqual(saved["next_scheduled_run"], "Paused")
            self.assertEqual(saved["nextScheduledRunUtc"], "Paused")
            self.assertEqual(saved["last_success_at"], "2026-11-06T11:17:44+00:00")
            self.assertIsNone(saved["lastError"])


if __name__ == "__main__":
    unittest.main()
