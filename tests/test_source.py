"""Tests for stream resolution in cogs.music.source.

Covers the available_at wait (YouTube 403s a googlevideo URL fetched before
the time yt-dlp reports, 2026-11) and create_source's handling of a search
that matches nothing. yt-dlp itself is never called: extract_info is patched.
"""

import asyncio
import shlex
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from yt_dlp import YoutubeDL

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))

from cogs.music import source as source_mod
from cogs.music.source import (
    FFMPEG_OPTIONS,
    MAX_AVAILABLE_AT_WAIT,
    YTDL_FORMAT,
    MusicSource,
    ffmpeg_before_options,
    seconds_until_available,
    stream_client,
)

NOW = 1_795_062_174.0


class SecondsUntilAvailableTest(unittest.TestCase):
    def test_no_available_at_means_no_wait(self):
        self.assertEqual(seconds_until_available({"url": "u"}, now=NOW), 0.0)
        self.assertEqual(seconds_until_available({"available_at": None}, now=NOW), 0)

    def test_future_timestamp_waits_the_difference(self):
        info = {"available_at": int(NOW) + 4}
        self.assertAlmostEqual(seconds_until_available(info, now=NOW), 4.0)

    def test_past_timestamp_does_not_wait(self):
        info = {"available_at": int(NOW) - 30}
        self.assertEqual(seconds_until_available(info, now=NOW), 0.0)

    def test_wait_is_capped(self):
        info = {"available_at": int(NOW) + 3600}
        self.assertEqual(
            seconds_until_available(info, now=NOW), float(MAX_AVAILABLE_AT_WAIT)
        )

    def test_merged_formats_use_the_latest(self):
        info = {
            "available_at": int(NOW) + 1,
            "requested_formats": [
                {"available_at": int(NOW) + 2},
                {"available_at": int(NOW) + 5},
                {},
            ],
        }
        self.assertAlmostEqual(seconds_until_available(info, now=NOW), 5.0)


def _patch_extract(result):
    return mock.patch.object(
        source_mod.ytdl, "extract_info", mock.Mock(return_value=result)
    )


class FetchStreamInfoTest(unittest.IsolatedAsyncioTestCase):
    async def test_sleeps_until_available(self):
        info = {"url": "https://example/videoplayback", "available_at": 123}
        sleep = mock.AsyncMock()
        with (
            _patch_extract(info),
            mock.patch.object(source_mod, "seconds_until_available", return_value=4.5),
            mock.patch.object(source_mod.asyncio, "sleep", sleep),
        ):
            got = await MusicSource.fetch_stream_info(
                {"webpage_url": "w", "title": "t"}
            )
        self.assertIs(got, info)
        sleep.assert_awaited_once_with(4.5)

    async def test_no_sleep_when_already_available(self):
        sleep = mock.AsyncMock()
        with (
            _patch_extract({"url": "u"}),
            mock.patch.object(source_mod.asyncio, "sleep", sleep),
        ):
            await MusicSource.fetch_stream_info({"webpage_url": "w", "title": "t"})
        sleep.assert_not_awaited()

    async def test_wait_is_cancellable(self):
        """A prefetch cancelled mid-wait must not linger or spawn anything."""
        with (
            _patch_extract({"url": "u"}),
            mock.patch.object(source_mod, "seconds_until_available", return_value=10),
        ):
            task = asyncio.ensure_future(
                MusicSource.fetch_stream_info({"webpage_url": "w", "title": "t"})
            )
            await asyncio.sleep(0.05)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task


class FormatSelectorTest(unittest.TestCase):
    """The selector must skip VISIONOS https URLs (they 403 on ffmpeg's open)."""

    def _pick(self, formats):
        ydl = YoutubeDL({"quiet": True})
        select = ydl.build_format_selector(YTDL_FORMAT)
        ctx = {
            "formats": formats,
            "has_merged_format": False,
            "incomplete_formats": True,
        }
        return next(select(ctx))

    def _fmt(self, fid, client, abr, protocol="https"):
        return {
            "format_id": fid,
            "url": f"https://r1---sn.googlevideo.com/videoplayback?itag={fid}&c={client}",
            "protocol": protocol,
            "ext": "webm",
            "acodec": "opus",
            "vcodec": "none",
            "abr": abr,
            "quality": abr,
        }

    def test_tv_format_preferred_over_better_visionos(self):
        formats = [
            self._fmt("251-tv", "TVHTML5", 120),
            self._fmt("251", "VISIONOS", 130),
        ]
        self.assertEqual(self._pick(formats)["format_id"], "251-tv")

    def test_visionos_hls_when_no_other_client(self):
        hls = self._fmt("234", "x", 100, protocol="m3u8_native")
        hls["url"] = (
            "https://manifest.googlevideo.com/api/manifest/hls_playlist/itag/234"
        )
        formats = [hls, self._fmt("251", "VISIONOS", 130)]
        self.assertEqual(self._pick(formats)["format_id"], "234")

    def test_falls_back_rather_than_failing(self):
        formats = [self._fmt("251", "VISIONOS", 130)]
        self.assertEqual(self._pick(formats)["format_id"], "251")


class FfmpegBeforeOptionsTest(unittest.TestCase):
    def test_headers_passed_without_cookie(self):
        info = {
            "http_headers": {
                "User-Agent": "Mozilla/5.0 (it's)",
                "Accept": "*/*",
                "Cookie": "SECRET=1",
            }
        }
        args = shlex.split(ffmpeg_before_options(info))
        hdr = args[args.index("-headers") + 1]
        self.assertEqual(hdr, "User-Agent: Mozilla/5.0 (it's)\r\nAccept: */*\r\n")
        self.assertNotIn("SECRET", " ".join(args))
        self.assertEqual(args[:2], ["-nostdin", "-reconnect"])

    def test_no_headers_is_the_base_options(self):
        self.assertEqual(ffmpeg_before_options({}), FFMPEG_OPTIONS["before_options"])

    def test_seek_comes_last(self):
        before = ffmpeg_before_options({"http_headers": {"A": "b"}}, 12.34)
        self.assertTrue(before.endswith(" -ss 12.3"))

    def test_stream_client(self):
        self.assertEqual(
            stream_client({"url": "https://x/videoplayback?itag=251&c=VISIONOS"}),
            "VISIONOS",
        )
        self.assertEqual(stream_client({}), "?")


class CreateSourceEmptySearchTest(unittest.IsolatedAsyncioTestCase):
    async def test_empty_search_result_is_no_results_not_a_crash(self):
        ctx = SimpleNamespace(guild="g", author="someone", send=mock.AsyncMock())
        with _patch_extract({"_type": "playlist", "entries": []}):
            got = await MusicSource.create_source(ctx, "rd-playlist https://x")
        self.assertIsNone(got)
        ctx.send.assert_awaited_once()
        self.assertIn("No results", ctx.send.await_args.kwargs["embed"].description)

    async def test_first_non_empty_entry_is_used(self):
        ctx = SimpleNamespace(guild="g", author="someone", send=mock.AsyncMock())
        entry = {"webpage_url": "w", "title": "t", "duration": 3}
        with _patch_extract({"entries": [None, entry]}):
            got = await MusicSource.create_source(ctx, "query")
        self.assertEqual(got["webpage_url"], "w")
        ctx.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
