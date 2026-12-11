from PySide6.QtCore import QObject, QEvent, Qt
from PySide6.QtWidgets import QToolTip, QWidget


class RouteLink(QObject):
    """Make a summary card and its child labels clickable without replacing chart events."""
    def __init__(self,widget,target,label):
        super().__init__(widget)
        self.widget,self.target = widget,target
        widget.setFocusPolicy(Qt.StrongFocus)
        widget.setAccessibleName("查看" + label)
        for child in [widget,*widget.findChildren(QWidget)]:
            child.setCursor(Qt.PointingHandCursor)
            child.installEventFilter(self)
        self.start = None

    def eventFilter(self,obj,event):
        if event.type()==QEvent.MouseButtonPress and event.button()==Qt.LeftButton:
            self.start = event.globalPosition().toPoint()
        elif event.type()==QEvent.MouseButtonRelease and event.button()==Qt.LeftButton:
            if self.start is not None and (event.globalPosition().toPoint()-self.start).manhattanLength()<6:
                QToolTip.hideText()
                self.widget.window().goto(self.target)
                self.start = None
                return True
        elif event.type()==QEvent.KeyPress and event.key() in (Qt.Key_Return,Qt.Key_Enter,Qt.Key_Space):
            QToolTip.hideText()
            self.widget.window().goto(self.target)
            return True
        return super().eventFilter(obj,event)
