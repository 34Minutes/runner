"""Startup arrow size and the resize greeting."""

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication, QMenu

from runner.config import (
    DEFAULT_TRIGGER_HEIGHT,
    DEFAULT_TRIGGER_WIDTH,
    AppConfig,
    ConfigManager,
    Launcher,
    Settings,
)
from runner.ui.add_dialog import AddEditDialog
from runner.ui.toggle_switch import ToggleSwitch
from runner.ui.greeting import (
    GREETING_LINES,
    StartupGreeting,
    bubble_box_size,
    ensure_visible_trigger_size,
    greeting_bubble_rect,
)
from runner.ui.greeting import GreetingBubble
from runner.ui.theme import use
from runner.ui.trigger import TriggerWidget


def test_settings_default_arrow_is_large_and_greeting_is_on():
    settings = Settings()
    assert settings.trigger_width == DEFAULT_TRIGGER_WIDTH == 120
    assert settings.trigger_height == DEFAULT_TRIGGER_HEIGHT == 96
    assert settings.show_startup_greeting is True
    assert settings.applied_visible_trigger_size is False


def test_old_config_keeps_small_arrow_until_ensure(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "runner.config.platformdirs.user_config_dir",
        lambda *a, **k: str(tmp_path),
    )
    path = tmp_path / "config.json"
    path.write_text(
        """
        {
          "version": 1,
          "settings": {
            "trigger_width": 53,
            "trigger_height": 53,
            "position_x": 1674,
            "position_y": 984
          },
          "launchers": []
        }
        """,
        encoding="utf-8",
    )
    mgr = ConfigManager()
    assert mgr.config.settings.trigger_width == 53
    assert mgr.had_saved_config is True
    assert mgr.config.settings.show_startup_greeting is True
    assert mgr.config.settings.applied_visible_trigger_size is False

    ensure_visible_trigger_size(mgr)
    assert mgr.config.settings.trigger_width == DEFAULT_TRIGGER_WIDTH
    assert mgr.config.settings.trigger_height == DEFAULT_TRIGGER_HEIGHT
    assert mgr.config.settings.applied_visible_trigger_size is True
    assert mgr.config.settings.position_x == 1674

    # A later smaller choice is left alone.
    mgr.update_settings(trigger_width=70, trigger_height=60)
    ensure_visible_trigger_size(mgr)
    assert mgr.config.settings.trigger_width == 70
    assert mgr.config.settings.trigger_height == 60


def test_missing_config_is_a_first_run(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "runner.config.platformdirs.user_config_dir",
        lambda *a, **k: str(tmp_path),
    )
    mgr = ConfigManager()
    assert mgr.config.settings.trigger_width == DEFAULT_TRIGGER_WIDTH
    assert mgr.had_saved_config is False
    assert mgr.config.settings.trigger_height == DEFAULT_TRIGGER_HEIGHT
    assert (tmp_path / "config.json").exists()


def test_each_launch_shows_the_greeting_bubble(qapp, qtbot):
    trigger = _shown_trigger(qtbot, 420, 280)
    greeting = StartupGreeting()
    try:
        greeting.present(trigger)
        QApplication.processEvents()
        assert trigger.width() == 120 and trigger.height() == 96
        assert trigger._greeting_highlight is True
        assert greeting.bubble.isVisible() is True
        _assert_greeting_text(greeting.bubble)
        assert greeting.border.isVisible() is True
        assert greeting.border.width() == trigger.width() + 16

        QApplication.sendEvent(trigger, QEvent(QEvent.Type.Enter))
        assert greeting.dismissed is True
        _wait_until_faded(qtbot, greeting, trigger)

        greeting.show_again(trigger)
        QApplication.processEvents()
        assert trigger._greeting_highlight is True
        assert greeting.bubble.isVisible() is True
        _assert_greeting_text(greeting.bubble)
    finally:
        greeting.shutdown()


def test_greeting_message_and_bubble_placement(qapp):
    assert GREETING_LINES == (
        "Resize arrow to preferred size",
        "Drag arrow to preferred location",
    )
    box_size = bubble_box_size()
    metrics = QFontMetrics(QFont())
    longest = max(metrics.horizontalAdvance(line) for line in GREETING_LINES)
    assert box_size.width() >= longest
    assert box_size.width() > box_size.height()
    box = QSize(260, 72)
    avail = QRect(0, 0, 1920, 1080)

    near_corner = QRect(1674, 984, 120, 96)
    rect, tail = greeting_bubble_rect(near_corner, box, avail)
    assert avail.contains(rect)
    assert not rect.intersects(near_corner.adjusted(-4, -4, 4, 4))
    assert tail == "right"

    near_origin = QRect(40, 40, 120, 96)
    rect, tail = greeting_bubble_rect(near_origin, box, avail)
    assert avail.contains(rect)
    assert not rect.intersects(near_origin)
    assert tail == "left"
    assert rect.left() > near_origin.right()


def test_greeting_shows_border_and_bubble_until_resize_or_click(qapp, qtbot):
    cfg = AppConfig()
    cfg.settings.trigger_width = 53
    cfg.settings.trigger_height = 53
    cfg.settings.position_x = 80
    cfg.settings.position_y = 80
    trigger = TriggerWidget(cfg)
    qtbot.addWidget(trigger)
    trigger.show()
    qtbot.waitExposed(trigger)

    greeting = StartupGreeting()
    try:
        greeting.present(trigger)
        QApplication.processEvents()
        assert greeting.bubble.isVisible()
        assert greeting.bubble.width() > 160
        _assert_greeting_text(greeting.bubble)
        assert trigger._greeting_highlight is True
        assert trigger._resize_margin == 14

        screen = trigger.screen() or QApplication.primaryScreen()
        if screen is not None and screen.availableGeometry().width() > 600:
            assert not greeting.bubble.frameGeometry().intersects(trigger.frameGeometry())

        # The rim sits outside the arrow, so the arrow keeps the size it was given.
        assert trigger.width() == 53 and trigger.height() == 53
        assert greeting.border.isVisible()
        assert greeting.border.width() == trigger.width() + 16
        assert greeting.border.height() == trigger.height() + 16
        assert greeting.border.pos() == trigger.pos() - QPoint(8, 8)
        if greeting.bubble._tail_side in ("left", "right"):
            assert abs(greeting.bubble.frameGeometry().center().y() - trigger.frameGeometry().center().y()) <= 1
        trigger.repaint()
        greeting.border.repaint()
        edge = trigger.grab().toImage().pixelColor(2, trigger.height() // 2)
        assert edge.red() < 80, edge.name()
        rim = greeting.border.grab().toImage().pixelColor(3, greeting.border.height() // 2)
        assert rim.red() > 180 and rim.green() > 120, rim.name()

        greeting._on_flash()
        assert trigger._greeting_flash_on is False
        trigger.repaint()

        greeting.dismiss_for_session()
        assert greeting.dismissed is True
        _wait_until_faded(qtbot, greeting, trigger)
        assert trigger._resize_margin == 8

        # Dismissed for this launch, including another present().
        greeting.present(trigger)
        assert greeting.bubble.isVisible() is False

        greeting.show_again(trigger)
        assert greeting.bubble.isVisible() is True
        assert trigger._greeting_highlight is True
    finally:
        greeting.shutdown()


def _wait_until_faded(qtbot, greeting: StartupGreeting, trigger: TriggerWidget) -> None:
    qtbot.waitUntil(
        lambda: (
            greeting.bubble.isVisible() is False
            and greeting.border.isVisible() is False
            and trigger._greeting_highlight is False
        ),
        timeout=2000,
    )


def _pointer_at(monkeypatch, point: QPoint) -> None:
    """Fix the pointer the greeting sees. A CI machine's real pointer can be anywhere."""

    class _Cursor:
        @staticmethod
        def pos() -> QPoint:
            return QPoint(point)

    monkeypatch.setattr("runner.ui.greeting.QCursor", _Cursor)


def _shown_trigger(qtbot, x: int, y: int) -> TriggerWidget:
    cfg = AppConfig()
    cfg.settings.trigger_width = 120
    cfg.settings.trigger_height = 96
    cfg.settings.position_x = x
    cfg.settings.position_y = y
    trigger = TriggerWidget(cfg)
    qtbot.addWidget(trigger)
    trigger.show()
    qtbot.waitExposed(trigger)
    return trigger


def test_hover_or_click_hides_the_border_until_restart(qapp, qtbot, monkeypatch):
    # Away from both arrows, or present() correctly skips the border.
    _pointer_at(monkeypatch, QPoint(-5000, -5000))
    trigger = _shown_trigger(qtbot, 400, 300)
    greeting = StartupGreeting()
    try:
        greeting.present(trigger)
        QApplication.processEvents()
        assert trigger._greeting_highlight is True
        assert greeting.bubble.isVisible() is True

        QApplication.sendEvent(trigger, QEvent(QEvent.Type.Enter))
        assert greeting.dismissed is True
        assert greeting.bubble.isVisible() is True
        assert trigger._greeting_highlight is True

        greeting.present(trigger)
        assert greeting.bubble.isVisible() is True
        _wait_until_faded(qtbot, greeting, trigger)
        greeting.present(trigger)
        assert greeting.bubble.isVisible() is False
        assert trigger._greeting_highlight is False
    finally:
        greeting.shutdown()

    trigger = _shown_trigger(qtbot, 500, 300)
    greeting = StartupGreeting()
    try:
        greeting.present(trigger)
        QApplication.processEvents()
        assert trigger._greeting_highlight is True
        center = QPoint(trigger.width() // 2, trigger.height() // 2)
        qtbot.mouseClick(trigger, Qt.MouseButton.LeftButton, pos=center)
        assert greeting.dismissed is True
        _wait_until_faded(qtbot, greeting, trigger)
        greeting.present(trigger)
        assert trigger._greeting_highlight is False
    finally:
        greeting.shutdown()


def test_an_up_to_date_message_fades_like_the_greeting(qapp, qtbot, monkeypatch):
    """A still pointer does not dismiss it. Hovering or clicking the arrow does."""
    trigger = _shown_trigger(qtbot, 360, 240)
    middle = trigger.mapToGlobal(QPoint(trigger.width() // 2, trigger.height() // 2))
    _pointer_at(monkeypatch, middle)
    greeting = StartupGreeting()
    try:
        greeting.show_again(
            trigger,
            lines=("This version is the latest",),
            even_under_pointer=True,
        )
        QApplication.processEvents()
        assert greeting.bubble._lines == ("This version is the latest",)
        assert greeting.bubble.isVisible() is True
        assert greeting.border.isVisible() is True
        assert trigger._greeting_highlight is True

        QApplication.sendEvent(trigger, QEvent(QEvent.Type.Enter))
        assert greeting.dismissed is False
        assert greeting.bubble.isVisible() is True

        _pointer_at(monkeypatch, middle + QPoint(4, 0))
        QApplication.sendEvent(trigger, QEvent(QEvent.Type.Enter))
        assert greeting.dismissed is True
        _wait_until_faded(qtbot, greeting, trigger)

        # Off the arrow, so bringing the greeting back is not dismissed at once.
        _pointer_at(monkeypatch, QPoint(-4000, -4000))
        greeting.show_again(trigger)
        assert greeting.bubble.isVisible() is True
        assert greeting.bubble._lines == GREETING_LINES
        qtbot.mouseClick(trigger, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
        assert greeting.dismissed is True
        _wait_until_faded(qtbot, greeting, trigger)
    finally:
        greeting.shutdown()


def test_dismiss_fades_the_warning_over_about_a_second(qapp, qtbot):
    trigger = _shown_trigger(qtbot, 640, 360)
    greeting = StartupGreeting()
    try:
        greeting.present(trigger)
        QApplication.processEvents()
        greeting.dismiss_for_session()
        assert greeting.bubble.isVisible() is True
        assert trigger._greeting_opacity == 1.0

        # Partway through, both are still showing and half-faded. Wait for that
        # point instead of a fixed time: a busy CI machine runs the timers late.
        qtbot.waitUntil(lambda: 0.15 < trigger._greeting_opacity < 0.9, timeout=2000)
        assert greeting.bubble.isVisible() is True
        assert trigger._greeting_highlight is True
        assert 0.15 < greeting.bubble._opacity < 0.9

        _wait_until_faded(qtbot, greeting, trigger)
        assert trigger._greeting_opacity == 1.0
        greeting.present(trigger)
        assert greeting.bubble.isVisible() is False
    finally:
        greeting.shutdown()


def test_arrow_already_under_the_pointer_skips_the_border(qapp, qtbot, monkeypatch):
    trigger = _shown_trigger(qtbot, 300, 300)
    # The pointer is over the middle of the arrow wherever the window manager put it.
    _pointer_at(monkeypatch, trigger.mapToGlobal(QPoint(trigger.width() // 2, trigger.height() // 2)))
    greeting = StartupGreeting()
    try:
        greeting.present(trigger)
        assert greeting.dismissed is True
        assert greeting.bubble.isVisible() is False
        assert trigger._greeting_highlight is False
    finally:
        greeting.shutdown()


def _assert_greeting_text(bubble: GreetingBubble) -> None:
    """The two instruction lines are dark, and the bubble fill stays yellow."""
    assert GREETING_LINES == (
        "Resize arrow to preferred size",
        "Drag arrow to preferred location",
    )
    bubble.repaint()
    image = bubble.grab().toImage()
    dark = False
    yellow = False
    for y in range(0, image.height(), 2):
        for x in range(0, image.width(), 2):
            color = image.pixelColor(x, y)
            if color.alpha() < 200:
                continue
            if color.red() < 80 and color.green() < 80 and color.blue() < 80:
                dark = True
            if color.red() > 200 and color.green() > 160 and color.blue() < 180:
                yellow = True
            if dark and yellow:
                return
    assert dark and yellow, (dark, yellow, image.width(), image.height())
    assert _has_near(image, (255, 241, 140)), "bubble fill is not the fixed yellow"


def _has_near(image, rgb: tuple[int, int, int], tolerance: int = 16) -> bool:
    for y in range(0, image.height(), 2):
        for x in range(0, image.width(), 2):
            color = image.pixelColor(x, y)
            if color.alpha() < 200:
                continue
            if (
                abs(color.red() - rgb[0]) <= tolerance
                and abs(color.green() - rgb[1]) <= tolerance
                and abs(color.blue() - rgb[2]) <= tolerance
            ):
                return True
    return False


def test_greeting_stays_yellow_on_every_color_scheme(qapp, qtbot):
    trigger = _shown_trigger(qtbot, 360, 240)
    greeting = StartupGreeting()
    try:
        greeting.present(trigger)
        QApplication.processEvents()
        for scheme_id in ("dark", "medium", "bright"):
            use(scheme_id)
            greeting.bubble.set_flash_on(True)
            greeting.border.set_flash_on(True)
            greeting.bubble.repaint()
            greeting.border.repaint()
            assert _has_near(greeting.bubble.grab().toImage(), (255, 241, 140)), scheme_id
            assert _has_near(greeting.border.grab().toImage(), (255, 230, 0)), scheme_id
    finally:
        use("dark")
        greeting.shutdown()


def test_bubble_click_dismisses_for_this_launch(qapp, qtbot):
    bubble = GreetingBubble()
    qtbot.addWidget(bubble)
    seen = []
    bubble.set_dismiss_handler(lambda: seen.append("dismiss"))
    bubble.show()
    qtbot.mouseClick(bubble, Qt.MouseButton.LeftButton)
    assert seen == ["dismiss"]
    assert bubble_box_size(bubble.font()).width() > 40


def test_greeting_switch_is_on_the_arrow_menu(qapp, qtbot):
    cfg = AppConfig()
    cfg.settings.show_startup_greeting = True
    trigger = TriggerWidget(cfg)
    qtbot.addWidget(trigger)
    trigger.show()
    seen = []
    trigger.greeting_toggled.connect(seen.append)

    trigger._show_context_menu(QPoint(12, 12))
    found = [
        menu
        for menu in trigger.findChildren(QMenu)
        if any(action.text() == "Exit" for action in menu.actions())
    ]
    menu = found[-1]
    qtbot.addWidget(menu)
    switches = [w for w in menu.findChildren(ToggleSwitch) if w.text() == "Show greeting message"]
    assert len(switches) == 1
    switch = switches[0]
    assert switch.isChecked() is True
    assert seen == []

    switch.click()
    assert seen == [False]
    assert switch.isChecked() is False
    menu.close()

    existing = Launcher.new("Calc", "calc")
    edit = AddEditDialog(existing)
    qtbot.addWidget(edit)
    add = AddEditDialog(None)
    qtbot.addWidget(add)
    for dialog in (edit, add):
        labels = [w.text() for w in dialog.findChildren(ToggleSwitch)]
        assert "Show greeting message" not in labels


def test_reset_brings_the_greeting_back_even_under_the_pointer(qapp, qtbot, monkeypatch):
    """Reset position and size shows the bubble again, after a dismiss and with
    the arrow landing under the pointer. A still pointer is not a hover."""
    trigger = _shown_trigger(qtbot, 300, 300)
    middle = trigger.mapToGlobal(QPoint(trigger.width() // 2, trigger.height() // 2))
    _pointer_at(monkeypatch, middle)
    greeting = StartupGreeting(show_bubble=False)
    try:
        greeting.dismiss_for_session()
        assert greeting.dismissed is True

        greeting.show_again(trigger, show_bubble=True, even_under_pointer=True)
        assert greeting.dismissed is False
        assert greeting.bubble.isVisible() is True
        assert trigger._greeting_highlight is True

        QApplication.sendEvent(trigger, QEvent(QEvent.Type.Enter))  # the arrow moved under it
        assert greeting.dismissed is False

        _pointer_at(monkeypatch, middle + QPoint(3, 0))  # now the pointer really moves
        QApplication.sendEvent(trigger, QEvent(QEvent.Type.Enter))
        assert greeting.dismissed is True
    finally:
        greeting.shutdown()


def _mouse(kind, widget, local: QPoint, buttons):
    from PySide6.QtGui import QMouseEvent

    button = Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton
    return QMouseEvent(kind, QPointF(local), QPointF(widget.mapToGlobal(local)),
                       button, buttons, Qt.KeyboardModifier.NoModifier)


def test_a_resize_whose_release_went_elsewhere_ends_on_the_next_move(qapp, qtbot):
    """On macOS a list that opens mid-resize can take the mouse release. The arrow
    must not keep resizing after the button is up, and the new size must be saved."""
    trigger = _shown_trigger(qtbot, 300, 300)
    saved = []
    trigger.size_changed.connect(lambda w, h: saved.append((w, h)))
    edge = QPoint(trigger.width() - 2, trigger.height() // 2)  # the right edge
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseButtonPress, trigger, edge, Qt.MouseButton.LeftButton))
    assert trigger._resizing is True
    grown = edge + QPoint(30, 0)
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseMove, trigger, grown, Qt.MouseButton.LeftButton))
    qapp.processEvents()
    width = trigger.width()
    # The release never arrives. The next move has no button held.
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseMove, trigger, grown + QPoint(40, 0), Qt.MouseButton.NoButton))
    qapp.processEvents()
    assert trigger._resizing is False
    assert trigger.width() == width
    assert saved == [(width, trigger.height())]


def test_a_drag_whose_release_went_elsewhere_saves_where_it_stopped(qapp, qtbot):
    trigger = _shown_trigger(qtbot, 300, 300)
    moved = []
    trigger.position_changed.connect(lambda x, y: moved.append((x, y)))
    middle = QPoint(trigger.width() // 2, trigger.height() // 2)
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseButtonPress, trigger, middle, Qt.MouseButton.LeftButton))
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseMove, trigger, middle + QPoint(25, 15), Qt.MouseButton.LeftButton))
    qapp.processEvents()
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseMove, trigger, middle, Qt.MouseButton.NoButton))
    assert trigger._dragging is False
    assert moved == [(trigger.x(), trigger.y())]


def test_a_resize_macos_does_itself_is_saved_once_it_stops(qapp, qtbot):
    """Dragging the very edge of the borderless arrow lets macOS resize it with no
    press or release reaching Runner. That size used to be lost until quit."""
    trigger = _shown_trigger(qtbot, 300, 300)
    saved = []
    trigger.size_changed.connect(lambda w, h: saved.append((w, h)))
    for step in range(1, 6):  # the window manager resizing it bit by bit
        trigger.resize(120 + step * 8, 96 + step * 5)
        qapp.processEvents()
    assert saved == []  # not while it is still changing
    qtbot.waitUntil(lambda: saved == [(160, 121)], timeout=2000)


def test_putting_back_the_saved_size_is_not_a_resize(qapp, qtbot):
    """Reset and a restart resize the arrow to the saved size. That must not count
    as the user's resize, which would dismiss the greeting Reset just showed."""
    trigger = _shown_trigger(qtbot, 300, 300)
    trigger.resize(200, 150)
    trigger._config.settings.trigger_width = 120
    trigger._config.settings.trigger_height = 96
    trigger._outside_resize_timer.stop()
    saved = []
    trigger.size_changed.connect(lambda w, h: saved.append((w, h)))
    trigger.update_size_from_settings()
    qtbot.wait(400)
    assert (trigger.width(), trigger.height()) == (120, 96)
    assert saved == []


def test_dragging_the_arrow_reports_start_and_finish_but_a_click_does_not(qapp, qtbot):
    trigger = _shown_trigger(qtbot, 300, 300)
    events = []
    trigger.drag_started.connect(lambda: events.append("started"))
    trigger.drag_finished.connect(lambda: events.append("finished"))
    middle = QPoint(trigger.width() // 2, trigger.height() // 2)

    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseButtonPress, trigger, middle, Qt.MouseButton.LeftButton))
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseButtonRelease, trigger, middle, Qt.MouseButton.NoButton))
    assert events == []  # a click is not a drag

    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseButtonPress, trigger, middle, Qt.MouseButton.LeftButton))
    for step in (10, 20, 30):
        QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseMove, trigger, middle + QPoint(step, 0), Qt.MouseButton.LeftButton))
    assert events == ["started"]
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseButtonRelease, trigger, middle, Qt.MouseButton.NoButton))
    assert events == ["started", "finished"]


def test_reset_mid_drag_still_finishes_the_drag(qapp, qtbot):
    trigger = _shown_trigger(qtbot, 300, 300)
    events = []
    trigger.drag_finished.connect(lambda: events.append("finished"))
    middle = QPoint(trigger.width() // 2, trigger.height() // 2)
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseButtonPress, trigger, middle, Qt.MouseButton.LeftButton))
    QApplication.sendEvent(trigger, _mouse(QEvent.Type.MouseMove, trigger, middle + QPoint(20, 0), Qt.MouseButton.LeftButton))
    trigger.cancel_pointer_gesture()
    assert events == ["finished"]
