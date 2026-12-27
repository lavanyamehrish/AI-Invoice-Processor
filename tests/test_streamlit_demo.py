import shutil

import pytest
from streamlit.testing.v1 import AppTest


def test_demo_results_are_session_local_and_clearable():
    first = AppTest.from_file("../streamlit_demo.py").run()
    assert not first.exception
    assert not first.get("file_uploader")
    first.button[0].click().run()
    assert not first.exception
    assert first.subheader[0].value == "Approved"

    second = AppTest.from_file("../streamlit_demo.py").run()
    assert not second.exception
    assert not second.subheader

    first.selectbox[0].select("PNG invoice").run()
    assert not first.subheader
    first.selectbox[0].select("Text PDF").run()
    assert first.subheader[0].value == "Approved"
    first.button[1].click().run()
    assert not first.subheader


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="requires Tesseract")
def test_demo_scan_is_flagged_for_review():
    demo = AppTest.from_file("../streamlit_demo.py").run()
    demo.selectbox[0].select("Scanned PDF with a total mismatch").run()
    demo.button[0].click().run()
    assert not demo.exception
    assert demo.subheader[0].value == "Needs review"
    assert "total mismatch" in [message.value for message in demo.warning]
