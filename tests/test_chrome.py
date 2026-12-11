"""The app's own window frame: moving and resizing follow the mouse."""
import pytest

from toolkit import chrome


@pytest.fixture
def window():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no screen to open a window on")
    root.overrideredirect(True)
    root.minsize(300, 200)
    root.geometry("400x300+100+80")
    handle = tk.Frame(root, width=400, height=300)
    handle.pack(fill="both", expand=True)
    root.update()
    yield root, handle
    root.destroy()


def pull(root, handle, dx, dy):
    handle.event_generate("<ButtonPress-1>", rootx=500, rooty=400)
    handle.event_generate("<B1-Motion>", rootx=500 + dx, rooty=400 + dy, state=0x100)
    handle.event_generate("<ButtonRelease-1>", rootx=500 + dx, rooty=400 + dy)
    root.update()
    return chrome._box(root)


def test_title_bar_moves_the_window(window):
    root, handle = window
    chrome.bind_drag(handle, root)
    assert pull(root, handle, 60, 35) == (400, 300, 160, 115)


def test_corner_resizes_but_not_below_the_minimum(window):
    root, handle = window
    chrome.bind_drag(handle, root, chrome.BOTTOMRIGHT)
    assert pull(root, handle, 50, 40) == (450, 340, 100, 80)
    assert pull(root, handle, -900, -900) == (300, 200, 100, 80)


def test_left_edge_keeps_the_right_edge_still(window):
    root, handle = window
    chrome.bind_drag(handle, root, chrome.LEFT)
    assert pull(root, handle, -40, 0) == (440, 300, 60, 80)
    assert pull(root, handle, 900, 0) == (300, 300, 200, 80)


def test_nothing_moves_when_switched_off(window):
    root, handle = window
    chrome.bind_drag(handle, root, enabled=lambda: False)
    assert pull(root, handle, 60, 35) == (400, 300, 100, 80)
