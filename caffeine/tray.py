"""Native KDE Plasma 6 StatusNotifierItem + D-Bus Menu tray icon (via Gio)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

LOGGER = logging.getLogger(__name__)

SNI_OBJECT_PATH = "/StatusNotifierItem"
SNI_INTERFACE = "org.kde.StatusNotifierItem"
MENU_OBJECT_PATH = "/MenuBar"
MENU_INTERFACE = "com.canonical.dbusmenu"
WATCHER_BUS_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_OBJECT_PATH = "/StatusNotifierWatcher"
WATCHER_INTERFACE = "org.kde.StatusNotifierWatcher"

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <method name="ProvideXdgActivationToken">
      <arg name="token" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
    <signal name="NewToolTip"/>
  </interface>
</node>
"""

DBUSMENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
  </interface>
</node>
"""


@dataclass
class TrayViewState:
    """Presentation state rendered by the tray icon and context menu."""

    active: bool = False
    mode: str = "off"  # "off" | "manual" | "auto"
    manual: bool = False
    auto_mode: bool = False
    notifications: bool = True
    remaining_seconds: Optional[int] = None
    detected_sources: tuple[str, ...] = ()
    lid_closed: Optional[bool] = None
    reason: str = ""

    @property
    def icon_name(self) -> str:
        """Return icon name matching current mode."""
        if not self.active:
            return "caffeine-off"
        if self.mode == "auto":
            return "caffeine-auto"
        return "caffeine-on"


def format_duration(seconds: int) -> str:
    """Format a remaining duration concisely for menu/tooltip display."""
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    if minutes > 0:
        return f"{minutes}m {secs:02d}s" if minutes < 5 else f"{minutes}m"
    return f"{secs}s"


class TrayIcon:
    """Exports StatusNotifierItem + D-Bus menu on the user session bus."""

    def __init__(
        self,
        connection: Any,
        on_toggle: Callable[[], None],
        on_set_timed: Callable[[int], None],
        on_toggle_auto_mode: Callable[[], None],
        on_toggle_notifications: Callable[[], None],
        on_quit: Callable[[], None],
        icon_theme_path: Optional[Path] = None,
    ) -> None:
        from gi.repository import Gio, GLib

        self._bus = connection
        self._on_toggle = on_toggle
        self._on_set_timed = on_set_timed
        self._on_toggle_auto_mode = on_toggle_auto_mode
        self._on_toggle_notifications = on_toggle_notifications
        self._on_quit = on_quit

        self._icon_theme_path = str(icon_theme_path or (Path(__file__).resolve().parent.parent / "assets" / "icons"))
        self._pixmap_cache: dict[str, list[Any]] = {}
        # Render before serving D-Bus callbacks: image loaders may use D-Bus too.
        self._pixmap_variants = {
            name: GLib.Variant("a(iiay)", self._icon_pixmaps(name))
            for name in ("caffeine-off", "caffeine-on", "caffeine-auto")
        }
        self._state = TrayViewState()
        self._revision = 1
        self._sni_reg_id = 0
        self._menu_reg_id = 0
        self._watcher_watch_id = 0

        self._sni_node = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
        self._menu_node = Gio.DBusNodeInfo.new_for_xml(DBUSMENU_XML)

    def start(self) -> None:
        """Export D-Bus objects and register with StatusNotifierWatcher."""
        from gi.repository import Gio

        self._sni_reg_id = self._bus.register_object(
            SNI_OBJECT_PATH,
            self._sni_node.interfaces[0],
            self._handle_sni_method,
            self._handle_sni_get_property,
            None,
        )
        self._menu_reg_id = self._bus.register_object(
            MENU_OBJECT_PATH,
            self._menu_node.interfaces[0],
            self._handle_menu_method,
            self._handle_menu_get_property,
            None,
        )
        self._watcher_watch_id = Gio.bus_watch_name_on_connection(
            self._bus,
            WATCHER_BUS_NAME,
            Gio.BusNameWatcherFlags.NONE,
            self._on_watcher_appeared,
            None,
        )
        self._register_with_watcher()

    def stop(self) -> None:
        """Unexport D-Bus objects and stop watching StatusNotifierWatcher."""
        from gi.repository import Gio

        if self._watcher_watch_id:
            Gio.bus_unwatch_name(self._watcher_watch_id)
            self._watcher_watch_id = 0
        if self._sni_reg_id:
            self._bus.unregister_object(self._sni_reg_id)
            self._sni_reg_id = 0
        if self._menu_reg_id:
            self._bus.unregister_object(self._menu_reg_id)
            self._menu_reg_id = 0

    def _on_watcher_appeared(self, _conn: Any, _name: str, _owner: str) -> None:
        self._register_with_watcher()

    def _register_with_watcher(self) -> None:
        from gi.repository import Gio, GLib

        try:
            self._bus.call(
                WATCHER_BUS_NAME,
                WATCHER_OBJECT_PATH,
                WATCHER_INTERFACE,
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (SNI_OBJECT_PATH,)),
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
                self._on_register_complete,
            )
        except Exception as exc:
            LOGGER.warning("StatusNotifierWatcher registration call failed: %s", exc)

    @staticmethod
    def _on_register_complete(source: Any, result: Any) -> None:
        try:
            source.call_finish(result)
        except Exception as exc:
            LOGGER.debug("StatusNotifierWatcher registration response: %s", exc)

    def update(self, new_state: TrayViewState) -> None:
        """Update tray state and notify Plasma if icon, tooltip, or menu changed."""
        from gi.repository import GLib

        old = self._state
        self._state = new_state

        icon_changed = old.icon_name != new_state.icon_name
        tooltip_changed = self._tooltip_tuple(old) != self._tooltip_tuple(new_state)
        menu_changed = old != new_state

        if icon_changed:
            self._emit_sni_signal("NewIcon")
        if tooltip_changed:
            self._emit_sni_signal("NewToolTip")
        if menu_changed:
            self._revision += 1
            try:
                self._bus.emit_signal(
                    None,
                    MENU_OBJECT_PATH,
                    MENU_INTERFACE,
                    "LayoutUpdated",
                    GLib.Variant("(ui)", (self._revision, 0)),
                )
            except Exception as exc:
                LOGGER.debug("Failed emitting LayoutUpdated: %s", exc)

    def _emit_sni_signal(self, name: str) -> None:
        try:
            self._bus.emit_signal(
                None,
                SNI_OBJECT_PATH,
                SNI_INTERFACE,
                name,
                None,
            )
        except Exception as exc:
            LOGGER.debug("Failed emitting %s: %s", name, exc)

    @staticmethod
    def _tooltip_tuple(state: TrayViewState) -> tuple[str, list[Any], str, str]:
        if state.active:
            if state.mode == "auto":
                sources = ", ".join(state.detected_sources) if state.detected_sources else "Active task"
                title = f"Caffeine: ACTIVE (Auto: {sources})"
            elif state.remaining_seconds is not None:
                title = f"Caffeine: ACTIVE ({format_duration(state.remaining_seconds)} left)"
            else:
                title = "Caffeine: ACTIVE (Manual)"
            body = "Suspend, screen lock, and lid-close sleep are blocked.\nClick to turn off."
        else:
            title = "Caffeine: Inactive"
            if state.auto_mode:
                body = "Auto mode is armed (watching for active tasks).\nClick to activate manually."
            else:
                body = "Normal power and lock rules active.\nClick to keep laptop awake."
        return (state.icon_name, [], title, body)

    def _icon_path(self, name: str) -> str:
        return str(Path(self._icon_theme_path) / f"{name}.svg")

    def _icon_pixmaps(self, name: str) -> list[Any]:
        """Provide SNI network-order ARGB pixels even if theme lookup fails."""
        if name in self._pixmap_cache:
            return self._pixmap_cache[name]
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        gi.require_version("Rsvg", "2.0")
        from gi.repository import GdkPixbuf, Rsvg

        pixmaps = []
        try:
            # Render with librsvg directly; generic image loaders may spawn
            # sandboxed helpers that stall inside a systemd user service.
            source = Rsvg.Handle.new_from_file(self._icon_path(name)).get_pixbuf()
            for size in (22, 32, 48, 64):
                pixbuf = source.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)
                pixels = pixbuf.get_pixels()
                channels = pixbuf.get_n_channels()
                stride = pixbuf.get_rowstride()
                argb = bytearray()
                for y in range(pixbuf.get_height()):
                    for x in range(pixbuf.get_width()):
                        offset = y * stride + x * channels
                        r, g, b = pixels[offset:offset + 3]
                        a = pixels[offset + 3] if channels == 4 else 255
                        argb.extend((a, r, g, b))
                pixmaps.append((pixbuf.get_width(), pixbuf.get_height(), bytes(argb)))
        except Exception as exc:
            LOGGER.warning("Cannot render tray icon %s: %s", name, exc)
        self._pixmap_cache[name] = pixmaps
        return pixmaps

    def _handle_sni_get_property(
        self,
        _conn: Any,
        _sender: str,
        _path: str,
        _iface: str,
        prop: str,
    ) -> Any:
        from gi.repository import GLib

        state = self._state
        empty_pixmap: list[Any] = []
        mapping = {
            "Category": GLib.Variant("s", "SystemServices"),
            "Id": GLib.Variant("s", "caffeine"),
            "Title": GLib.Variant("s", "Caffeine"),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconThemePath": GLib.Variant("s", self._icon_theme_path),
            # An empty name tells Plasma to use IconPixmap, bypassing theme caches.
            "IconName": GLib.Variant("s", ""),
            "IconPixmap": self._pixmap_variants[state.icon_name],
            "OverlayIconName": GLib.Variant("s", ""),
            "OverlayIconPixmap": GLib.Variant("a(iiay)", empty_pixmap),
            "AttentionIconName": GLib.Variant("s", ""),
            "AttentionIconPixmap": GLib.Variant("a(iiay)", empty_pixmap),
            "AttentionMovieName": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", (
                self._icon_path(state.icon_name), [],
                *self._tooltip_tuple(state)[2:],
            )),
            "Menu": GLib.Variant("o", MENU_OBJECT_PATH),
            "ItemIsMenu": GLib.Variant("b", False),
        }
        return mapping.get(prop)

    def _handle_sni_method(
        self,
        _conn: Any,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        _params: Any,
        invocation: Any,
    ) -> None:
        from gi.repository import GLib

        if method in ("Activate", "SecondaryActivate"):
            GLib.idle_add(self._invoke_callback, self._on_toggle)
        invocation.return_value(None)

    @staticmethod
    def _invoke_callback(callback: Callable[[], None]) -> bool:
        callback()
        return False

    @staticmethod
    def _invoke_timed_callback(callback: Callable[[int], None], minutes: int) -> bool:
        callback(minutes)
        return False

    def _build_menu_nodes(self) -> dict[int, tuple[dict[str, Any], list[int]]]:
        from gi.repository import GLib

        state = self._state

        if state.active:
            if state.mode == "auto":
                sources = ", ".join(state.detected_sources) if state.detected_sources else "Active task"
                header = f"● Caffeine ACTIVE — Auto ({sources})"
            elif state.remaining_seconds is not None:
                header = f"● Caffeine ACTIVE — {format_duration(state.remaining_seconds)} left"
            else:
                header = "● Caffeine ACTIVE — Manual"
            detail = "Lid close, suspend & screen lock blocked"
            toggle_label = "Turn Caffeine Off"
            toggle_icon = "caffeine-off"
        else:
            header = "○ Caffeine Inactive"
            detail = "Auto mode armed (watching active tasks)" if state.auto_mode else "Normal sleep & lock active"
            toggle_label = "Turn Caffeine On"
            toggle_icon = "caffeine-on"

        nodes: dict[int, tuple[dict[str, Any], list[int]]] = {
            0: ({"children-display": GLib.Variant("s", "submenu")}, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]),
            1: (
                {
                    "label": GLib.Variant("s", header),
                    "enabled": GLib.Variant("b", False),
                },
                [],
            ),
            2: (
                {
                    "label": GLib.Variant("s", detail),
                    "enabled": GLib.Variant("b", False),
                },
                [],
            ),
            3: ({"type": GLib.Variant("s", "separator")}, []),
            4: (
                {
                    "label": GLib.Variant("s", toggle_label),
                    "icon-name": GLib.Variant("s", self._icon_path(toggle_icon)),
                    "enabled": GLib.Variant("b", True),
                },
                [],
            ),
            5: (
                {
                    "label": GLib.Variant("s", "Stay Awake For..."),
                    "children-display": GLib.Variant("s", "submenu"),
                    "enabled": GLib.Variant("b", True),
                },
                [51, 52, 53, 54, 55],
            ),
            51: ({"label": GLib.Variant("s", "30 minutes"), "enabled": GLib.Variant("b", True)}, []),
            52: ({"label": GLib.Variant("s", "1 hour"), "enabled": GLib.Variant("b", True)}, []),
            53: ({"label": GLib.Variant("s", "2 hours"), "enabled": GLib.Variant("b", True)}, []),
            54: ({"label": GLib.Variant("s", "4 hours"), "enabled": GLib.Variant("b", True)}, []),
            55: ({"label": GLib.Variant("s", "Indefinitely"), "enabled": GLib.Variant("b", True)}, []),
            6: ({"type": GLib.Variant("s", "separator")}, []),
            7: (
                {
                    "label": GLib.Variant("s", "Auto-activate for active tasks"),
                    "toggle-type": GLib.Variant("s", "checkmark"),
                    "toggle-state": GLib.Variant("i", 1 if state.auto_mode else 0),
                    "enabled": GLib.Variant("b", True),
                },
                [],
            ),
            8: (
                {
                    "label": GLib.Variant("s", "Desktop notifications"),
                    "toggle-type": GLib.Variant("s", "checkmark"),
                    "toggle-state": GLib.Variant("i", 1 if state.notifications else 0),
                    "enabled": GLib.Variant("b", True),
                },
                [],
            ),
            9: ({"type": GLib.Variant("s", "separator")}, []),
            10: (
                {
                    "label": GLib.Variant("s", "Quit"),
                    "icon-name": GLib.Variant("s", "application-exit"),
                    "enabled": GLib.Variant("b", True),
                },
                [],
            ),
        }
        return nodes

    @staticmethod
    def _filter_props(props: dict[str, Any], prop_names: list[str]) -> dict[str, Any]:
        if not prop_names:
            return props
        wanted = set(prop_names)
        return {k: v for k, v in props.items() if k in wanted}

    def _render_layout_node(
        self,
        nodes: dict[int, tuple[dict[str, Any], list[int]]],
        item_id: int,
        depth: int,
        prop_names: list[str],
    ) -> tuple[int, dict[str, Any], list[Any]]:
        from gi.repository import GLib

        props, child_ids = nodes.get(item_id, ({}, []))
        filtered = self._filter_props(props, prop_names)
        children_variants: list[Any] = []
        if depth != 0 and child_ids:
            next_depth = -1 if depth < 0 else depth - 1
            for cid in child_ids:
                child_tuple = self._render_layout_node(nodes, cid, next_depth, prop_names)
                children_variants.append(GLib.Variant("(ia{sv}av)", child_tuple))
        return (item_id, filtered, children_variants)

    def _dispatch_menu_click(self, item_id: int) -> None:
        from gi.repository import GLib

        timed_minutes = {51: 30, 52: 60, 53: 120, 54: 240, 55: 0}
        if item_id == 4:
            GLib.idle_add(self._invoke_callback, self._on_toggle)
        elif item_id in timed_minutes:
            GLib.idle_add(self._invoke_timed_callback, self._on_set_timed, timed_minutes[item_id])
        elif item_id == 7:
            GLib.idle_add(self._invoke_callback, self._on_toggle_auto_mode)
        elif item_id == 8:
            GLib.idle_add(self._invoke_callback, self._on_toggle_notifications)
        elif item_id == 10:
            GLib.idle_add(self._invoke_callback, self._on_quit)

    def _handle_menu_get_property(
        self,
        _conn: Any,
        _sender: str,
        _path: str,
        _iface: str,
        prop: str,
    ) -> Any:
        from gi.repository import GLib

        mapping = {
            "Version": GLib.Variant("u", 3),
            "TextDirection": GLib.Variant("s", "ltr"),
            "Status": GLib.Variant("s", "normal"),
            "IconThemePath": GLib.Variant("as", [self._icon_theme_path]),
        }
        return mapping.get(prop)

    def _handle_menu_method(
        self,
        _conn: Any,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        params: Any,
        invocation: Any,
    ) -> None:
        from gi.repository import GLib

        nodes = self._build_menu_nodes()
        if method == "GetLayout":
            parent_id, depth, prop_names = params.unpack()
            layout = self._render_layout_node(nodes, parent_id, depth, prop_names)
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self._revision, layout)))
            return

        if method == "GetGroupProperties":
            ids, prop_names = params.unpack()
            result = []
            for item_id in ids:
                if item_id in nodes:
                    result.append((item_id, self._filter_props(nodes[item_id][0], prop_names)))
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (result,)))
            return

        if method == "GetProperty":
            item_id, name = params.unpack()
            props = nodes.get(item_id, ({}, []))[0]
            val = props.get(name, GLib.Variant("s", ""))
            invocation.return_value(GLib.Variant("(v)", (val,)))
            return

        if method == "Event":
            item_id, event_id, _data, _timestamp = params.unpack()
            if event_id == "clicked":
                self._dispatch_menu_click(item_id)
            invocation.return_value(None)
            return

        if method == "EventGroup":
            events = params.unpack()[0]
            for item_id, event_id, _data, _timestamp in events:
                if event_id == "clicked":
                    self._dispatch_menu_click(item_id)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
            return

        if method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
            return

        if method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
            return

        invocation.return_value(None)
