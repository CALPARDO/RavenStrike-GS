from PySide6.QtGui import QImage

from appearance import macos_icon


def test_macos_icon_margins(tmp_path):
    path = tmp_path / "dock.png"
    assert macos_icon().save(str(path))
    image = QImage(str(path))
    assert image.width() == image.height() == 1024
    for offset in (99, 100, 923, 924):
        expected = 255 if 100 <= offset < 924 else 0
        assert image.pixelColor(offset, 512).alpha() == expected
        assert image.pixelColor(512, offset).alpha() == expected
