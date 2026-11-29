from __future__ import annotations

from bs4 import BeautifulSoup

from app.parse import extract_image_urls

BASE = "https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html"


def _images(html: str, jsonld=()):
    return extract_image_urls(BeautifulSoup(html, "html.parser"), BASE, jsonld_images=jsonld)


def test_srcset_picks_largest_candidate():
    html = """
    <img srcset="https://cdn.dubicars.com/a-320.jpg 320w,
                 https://cdn.dubicars.com/a-1600.jpg 1600w,
                 https://cdn.dubicars.com/a-800.jpg 800w">
    """
    assert _images(html) == ["https://cdn.dubicars.com/a-1600.jpg"]


def test_lazy_attributes_and_relative_urls():
    html = """
    <img data-src="/images/1.jpg">
    <img data-original="images/2.jpg">
    <img data-lazy-src="//cdn.dubicars.com/images/3.jpg">
    <img src="https://cdn.dubicars.com/images/4.jpg">
    """
    images = _images(html)

    assert images == [
        "https://www.dubicars.com/images/1.jpg",
        "https://www.dubicars.com/images/2.jpg",
        "https://cdn.dubicars.com/images/3.jpg",
        "https://cdn.dubicars.com/images/4.jpg",
    ]


def test_duplicates_are_removed():
    html = """
    <img src="https://cdn.dubicars.com/images/1.jpg">
    <img data-src="https://cdn.dubicars.com/images/1.jpg#gallery">
    <meta property="og:image" content="https://cdn.dubicars.com/images/1.jpg">
    """
    assert _images(html) == ["https://cdn.dubicars.com/images/1.jpg"]


def test_jsonld_images_and_image_objects():
    html = "<html><body></body></html>"
    jsonld = [
        "https://cdn.dubicars.com/json/1.jpg",
        {"@type": "ImageObject", "contentUrl": "https://cdn.dubicars.com/json/2.jpg"},
    ]
    assert _images(html, jsonld=jsonld) == [
        "https://cdn.dubicars.com/json/1.jpg",
        "https://cdn.dubicars.com/json/2.jpg",
    ]


def test_metadata_images_and_backgrounds():
    html = """
    <meta property="og:image" content="https://cdn.dubicars.com/og.jpg">
    <meta name="twitter:image" content="https://cdn.dubicars.com/tw.jpg">
    <div style="background-image: url('https://cdn.dubicars.com/bg.jpg')"></div>
    """
    images = _images(html)

    assert images == [
        "https://cdn.dubicars.com/bg.jpg",
        "https://cdn.dubicars.com/og.jpg",
        "https://cdn.dubicars.com/tw.jpg",
    ]


def test_junk_and_data_uris_are_skipped():
    html = """
    <img src="data:image/gif;base64,R0lGODlh">
    <img src="https://www.dubicars.com/static/logo.png">
    <img src="https://cdn.dubicars.com/assets/spinner.gif">
    <img src="https://cdn.dubicars.com/images/ok.jpg">
    """
    assert _images(html) == ["https://cdn.dubicars.com/images/ok.jpg"]
