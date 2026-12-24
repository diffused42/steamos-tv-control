"""Colors and shapes. Ink, off-white and one amber accent, like a standby light."""

QSS = """
* { font-size: 15px; color: #e9eef2; }
QMainWindow, QStackedWidget, QScrollArea, #page { background: #101b26; border: none; }
#nav { background: #0b131b; }
#navTitle { font-size: 19px; font-weight: 700; padding: 22px 20px 14px 20px; }
#navFoot { color: #93a4b3; font-size: 13px; padding: 14px 20px; }
#nav QPushButton {
    background: transparent; border: none; border-left: 4px solid transparent;
    text-align: left; padding: 14px 16px; font-size: 16px; border-radius: 0;
}
#nav QPushButton:hover { background: #14212e; }
#nav QPushButton:checked { background: #182838; border-left-color: #f2b544; font-weight: 600; }
#nav QPushButton:focus { background: #1e3144; }
#title { font-size: 27px; font-weight: 700; }
#lead { color: #b9c6d1; font-size: 16px; }
#section { font-size: 18px; font-weight: 600; padding-top: 10px; }
#muted { color: #a3b3c0; }
#fix { color: #f6cf85; }
#card { background: #182838; border-radius: 8px; }
#card QLabel { background: transparent; }
#cardTitle { font-size: 16px; font-weight: 600; }
#notice { background: #3a2f16; border-radius: 8px; padding: 12px 14px; color: #fbe3b0; }
#sim { background: #f2b544; color: #101b26; font-weight: 700; padding: 6px 20px; }
#verdict { font-size: 36px; font-weight: 700; }
#chip { border-radius: 5px; padding: 4px 0; font-weight: 700; font-size: 14px; }
#chip[kind="Pass"] { background: #1f5a42; color: #d5f6e6; }
#chip[kind="Fail"] { background: #7a2b2b; color: #ffe1de; }
#chip[kind="Unknown"] { background: #46525e; color: #eef2f5; }
QPushButton {
    background: #26394b; border: 2px solid transparent; border-radius: 7px;
    padding: 11px 20px; font-size: 16px;
}
QPushButton:hover { background: #2f475d; }
QPushButton:focus { border-color: #f2b544; }
QPushButton:disabled { background: #182430; color: #71808d; }
QPushButton#primary { background: #f2b544; color: #101b26; font-weight: 700; }
QPushButton#primary:hover { background: #ffc85f; }
QPushButton#primary:focus { border-color: #ffffff; }
QPushButton#primary:disabled { background: #4b422c; color: #a59a80; }
QCheckBox { spacing: 12px; padding: 7px 4px; border: 2px solid transparent; border-radius: 6px; }
QCheckBox:focus { border-color: #f2b544; }
QCheckBox::indicator {
    width: 20px; height: 20px; border: 2px solid #8fa1b0; border-radius: 4px; background: #0b131b;
}
QCheckBox::indicator:checked { background: #f2b544; border-color: #f2b544; }
QProgressBar { background: #0b131b; border: none; border-radius: 5px; height: 10px; }
QProgressBar::chunk { background: #f2b544; border-radius: 5px; }
QScrollBar:vertical { background: transparent; width: 12px; }
QScrollBar::handle:vertical { background: #34495c; border-radius: 6px; min-height: 40px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QMessageBox, QDialog { background: #182838; }
"""
