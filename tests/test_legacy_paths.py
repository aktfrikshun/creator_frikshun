import tempfile
import unittest
from pathlib import Path
from frikshun_creator.legacy_paths import map_path, map_metadata, verify_file, LEGACY_UPLOADS, LEGACY_ARCHIVE, LEGACY_STUDIO
from frikshun_creator.private_entrypoint import validate, DRY_RUN

class LegacyPathsTest(unittest.TestCase):
    def test_exact_mapping(self):
        self.assertEqual(map_path(LEGACY_UPLOADS + "/test/a.png"), "/app/instance/uploads/test/a.png")
        self.assertEqual(map_path("instance/uploads/test/a.png"), "/app/instance/uploads/test/a.png")
        self.assertEqual(map_path("uploads/a.png"), "/app/instance/uploads/a.png")
        self.assertEqual(map_path(LEGACY_ARCHIVE + "/canon/test.md"), "/app/canon/archive/canon/test.md")
        self.assertEqual(map_path(LEGACY_STUDIO + "/AGENTS.md"), "/app/canon/studio/AGENTS.md")
        self.assertEqual(map_path("/app/canon/studio/AGENTS.md"), "/app/canon/studio/AGENTS.md")
        self.assertEqual(map_path("", allow_url=True), "")
        self.assertEqual(map_path("https://example.invalid/a", allow_url=True), "https://example.invalid/a")
    def test_no_guess_or_escape(self):
        for path in (LEGACY_UPLOADS + "-other/file", LEGACY_UPLOADS + "/../token.json", LEGACY_ARCHIVE,
                     "/etc/passwd", "/Users/allentaylor/.aws/credentials", "other/a.png", "uploads/./a.png", "uploads//a.png"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                map_path(path)
    def test_metadata_nested_only(self):
        record = {"caption": LEGACY_UPLOADS + "/a.png", "additional_media": [{"media_path": LEGACY_UPLOADS + "/a.png"}],
                  "history": [{"path": "uploads/b.jpg"}], "frame_paths": ["uploads/c.jpg"],
                  "draft_path": "uploads/d.json", "metadata_path": "uploads/e.json"}
        mapped = map_metadata(record)
        self.assertEqual(mapped["caption"], record["caption"])
        self.assertEqual(mapped["additional_media"][0]["media_path"], "/app/instance/uploads/a.png")
        self.assertEqual(mapped["history"][0]["path"], "/app/instance/uploads/b.jpg")
        self.assertEqual(mapped["frame_paths"], ["/app/instance/uploads/c.jpg"])
        self.assertEqual(mapped["draft_path"], "/app/instance/uploads/d.json")
        self.assertEqual(mapped["metadata_path"], "/app/instance/uploads/e.json")
    def test_file_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "root"
            root.mkdir()
            (root / "item").write_text("synthetic")
            self.assertEqual(verify_file(root, root / "item"), root / "item")
            (root / "escape").symlink_to(root / "item")
            with self.assertRaises(ValueError): verify_file(root, root / "escape")
            with self.assertRaises(ValueError): verify_file(root, root / "missing")
    def test_private_entrypoint(self):
        with tempfile.TemporaryDirectory() as temp:
            env = {key:"true" for key in DRY_RUN}
            env.update(DATABASE_URL="sqlite+pysqlite:///:memory:", CREATOR_AUTH_REQUIRED="true",
                       MODEL_SUBMISSION_PUBLIC_ENABLED="false", FAN_COMMENT_AUTO_REPLY="false")
            validate(env, Path(temp))
            for key,value in (("FANVUE_DRY_RUN","false"),("FANVUE_CLIENT_SECRET","dummy"),
                              ("MODEL_SUBMISSION_PUBLIC_ENABLED","true"),("GOOGLE_OAUTH_CLIENT_ID","dummy")):
                with self.assertRaises(ValueError): validate(dict(env, **{key:value}), Path(temp))
            (Path(temp) / "fanvue_oauth.json").write_text("{}")
            with self.assertRaises(ValueError): validate(env, Path(temp))
