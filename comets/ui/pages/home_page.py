
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QGridLayout,
)


class HomePage(QWidget):
    def __init__(self, on_connect, on_page):
        super().__init__()

        layout = QVBoxLayout(self)

        title = QLabel("Welcome to COMETS")
        title.setObjectName("PageTitle")

        subtitle = QLabel(
            "DWARF Mini control and imaging — Windows edition"
        )
        subtitle.setObjectName("Subtitle")

        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.notice = QLabel(
            "Connect to your DWARF Mini to begin."
        )
        self.notice.setWordWrap(True)
        self.notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.notice.setObjectName("Notice")
        layout.addWidget(self.notice)

        grid = QGridLayout()

        for i, (label, page) in enumerate([
            ("TRACK", "tracking"),
            ("MOSAIC", "mosaic"),
            ("CAMERA", "camera"),
            ("SETTINGS", "settings"),
        ]):
            button = QPushButton(label)
            button.setObjectName("ActionButton")
            button.setMinimumHeight(76)
            button.clicked.connect(
                lambda checked=False, p=page: on_page(p)
            )
            grid.addWidget(button, i // 2, i % 2)

        layout.addLayout(grid)

        self.connect_button = QPushButton(
            "CONNECT TO DWARF MINI"
        )
        self.connect_button.setMinimumHeight(48)
        self.connect_button.clicked.connect(on_connect)

        layout.addWidget(self.connect_button)
        layout.addStretch(1)

    def set_connection_message(self, message):
        self.notice.setText(message)

    def set_connection_state(self, state):
        if state == "connected":
            self.connect_button.setText("DISCONNECT FROM DWARF MINI")
            self.connect_button.setEnabled(True)
        elif state == "connecting":
            self.connect_button.setText("CONNECTING...")
            self.connect_button.setEnabled(False)
        else:
            self.connect_button.setText("CONNECT TO DWARF MINI")
            self.connect_button.setEnabled(True)
