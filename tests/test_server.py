import json
import unittest
from unittest.mock import patch

from azure_graph_onedrive_mcp import server


class PathHelpersTest(unittest.TestCase):
    def test_normalize_drive_path(self):
        self.assertEqual(server.normalize_drive_path(None), "")
        self.assertEqual(server.normalize_drive_path("/"), "")
        self.assertEqual(server.normalize_drive_path("/Projects/"), "Projects")
        self.assertEqual(server.normalize_drive_path("Documents/Projects"), "Documents/Projects")

    def test_drive_item_endpoint_root(self):
        self.assertEqual(
            server.drive_item_endpoint("drive-id", "", suffix="children"),
            "/drives/drive-id/root/children",
        )

    def test_drive_item_endpoint_path_encoding(self):
        self.assertEqual(
            server.drive_item_endpoint("drive-id", "Ai Science/a+b.txt", suffix="content"),
            "/drives/drive-id/root:/Ai%20Science/a%2Bb.txt:/content",
        )

    def test_sanitize_removes_bearer_and_access_token(self):
        text = 'Authorization: Bearer abc.def.ghi {"accessToken":"secret-token"}'
        redacted = server.sanitize(text)
        self.assertNotIn("abc.def.ghi", redacted)
        self.assertNotIn("secret-token", redacted)
        self.assertIn("Bearer [REDACTED]", redacted)


class GraphToolHelpersTest(unittest.TestCase):
    def test_list_onedrive_path_uses_default_drive(self):
        with patch.object(server, "get_default_drive_id", return_value="drive123"), patch.object(
            server, "graph_get_json", return_value={"value": [{"id": "1", "name": "file.txt"}]}
        ) as graph:
            result = server.list_onedrive_path("Projects", fetch_all=False)
            self.assertEqual(result["items"][0]["name"], "file.txt")
            graph.assert_called_once()
            self.assertIn("/drives/drive123/root:/Projects:/children", graph.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
