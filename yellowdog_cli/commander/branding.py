"""
The YellowDog dog, which the main window and the Usage Explorer each show at
their top right.
"""

from PyQt6.QtCore import QSize
from PyQt6.QtGui import QIcon, QPixmap

from yellowdog_cli.utils.paths import BRANDING_IMAGE

BRANDING_IMAGE_SIZE = 54


def branding_pixmap() -> QPixmap:
    """
    The dog drawn from the SVG at BRANDING_IMAGE_SIZE, crisp on any screen.
    """
    return QIcon(BRANDING_IMAGE).pixmap(QSize(BRANDING_IMAGE_SIZE, BRANDING_IMAGE_SIZE))
