"""Canonical source URLs for the `shared_url` hold (m1-transcripts-plan.md §4)."""

import pytest

from data_pipelines.processing.urls import canonical_source_url

CANONICAL = "https://www.emess.co.il/wp-content/uploads/2023/12/הרב.mp3"


@pytest.mark.parametrize(
    "url",
    [
        "https://www.emess.co.il/wp-content/uploads/2023/12/הרב.mp3",
        # Lessons 4623 and 4626: one file, two hosts.
        "https://media.kcm.fm/wp-uploads/2023/12/הרב.mp3",
        "https://files.93fm.co.il/uploads/2023/12/הרב.mp3",
        "http://emess.co.il/wp-content/uploads/2023/12/הרב.mp3",
        "https://WWW.Emess.co.il/wp-content/uploads/2023/12/%D7%94%D7%A8%D7%91.mp3",
        "  https://media.kcm.fm/wp-uploads/2023/12/הרב.mp3#t=10",
    ],
)
def test_the_three_hosts_and_their_spellings_are_one_file(url: str) -> None:
    assert canonical_source_url(url) == CANONICAL


@pytest.mark.parametrize(
    "url",
    [
        # Other paths on the alias hosts are left alone.
        "https://media.kcm.fm/some-page/",
        "https://files.93fm.co.il/other/2023/12/הרב.mp3",
        "https://harav.org/wp-content/uploads/2019/12/HM_SHUT_96_BO_5766.mp3",
        "https://www.youtube.com/watch?v=InDyHd2bKCA",
    ],
)
def test_other_urls_keep_their_host_path_and_query(url: str) -> None:
    assert canonical_source_url(url) == url


def test_different_files_stay_different() -> None:
    a = canonical_source_url("https://media.kcm.fm/wp-uploads/2024/06/דרך-חיים.mp3")
    b = canonical_source_url("https://www.emess.co.il/wp-content/uploads/2024/06/דרך-חיים-2.mp3")
    assert a != b
