import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from server.detection.apple_collection import AppleAccess, read_apple_tracks
from server.web.routes_admin import apple_music_collection


class AppleCollectionTests(unittest.IsolatedAsyncioTestCase):
    def test_only_music_metadata_without_duplicates_or_deleted_tracks(self):
        engine = create_engine("sqlite://")
        with Session(engine) as session:
            session.execute(text("CREATE TABLE djmdArtist(ID, Name)"))
            session.execute(text("INSERT INTO djmdArtist VALUES(1, 'Artist')"))
            session.execute(text("CREATE TABLE djmdContent(ID, Title, ArtistID, FolderPath, rb_local_deleted, created_at)"))
            session.execute(text("""
                INSERT INTO djmdContent VALUES
                  (1,'track',1,'apple-music:jp:1',0,1),
                  (2,'Track',1,'apple-music:jp:2',0,2),
                  (3,'local',1,'D:/apple-music:3',0,3),
                  (4,'deleted',1,'apple-music:jp:4',1,4),
                  (5,'',1,'apple-music:jp:5',0,5),
                  (6,'new',NULL,'apple-music:jp:6',NULL,6)
            """))
            db = SimpleNamespace(session=session, close=Mock())
            with patch("server.detection.apple_collection._import_pyrekordbox", return_value=(lambda: db, None)):
                self.assertEqual(read_apple_tracks(), [
                    {"artist":"", "title":"new"}, {"artist":"Artist", "title":"Track"}])
            self.assertEqual(session.scalar(text("PRAGMA query_only")), 1)
            db.close.assert_called_once()
        engine.dispose()

    @patch("server.detection.apple_collection.analysis_index")
    def test_reads_are_hints_but_initial_state_and_writes_are_silent(self, index):
        paths = [Mock(), Mock(), Mock()]
        def stamp(path, access, write):
            path.stat.return_value = SimpleNamespace(st_atime_ns=access, st_mtime_ns=write)
        for path in paths:
            stamp(path, 1, 1)
        index.return_value = ({"a": ("A", "Title")}, dict.fromkeys(paths, "a"))
        watcher = AppleAccess()
        self.assertIsNone(watcher.scan())
        for path in paths:
            stamp(path, 2, 1)
        stamp(paths[-1], 2, 2)
        self.assertIsNone(watcher.scan())
        for path in paths[:2]:
            stamp(path, 3, 1)
        self.assertEqual(watcher.scan(), ("A", "Title", "apple_access"))
        index.return_value = ({"a": ("A", "Title"), "b": ("B", "New")}, {})
        watcher.refresh_at = 0
        self.assertEqual(watcher.scan(), ("B", "New", "apple_import"))
        self.assertIsNone(watcher.scan())

    async def test_only_reports_mapping_status(self):
        request = Mock()
        request.app.state.ctx.mapping.get.return_value = {"path":"private.mp4"}
        with patch("server.web.routes_admin.read_apple_tracks", return_value=[{"artist":"A","title":"B"}]):
            self.assertEqual(await apple_music_collection(request),
                             [{"artist":"A","title":"B","key":"a|b","mapped":True}])

    async def test_error_hides_library_details(self):
        with patch("server.web.routes_admin.read_apple_tracks", side_effect=RuntimeError("private")):
            with self.assertRaises(HTTPException) as caught:
                await apple_music_collection(Mock())
            self.assertEqual(caught.exception.status_code, 503)
            self.assertNotIn("private", caught.exception.detail)
