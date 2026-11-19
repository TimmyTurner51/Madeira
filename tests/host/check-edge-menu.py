#!/usr/bin/env python3
"""The edge-swipe menu: the only way into the in-game menu with no back button.

iOS has no Android-style back button. The launch bubble ("starting screen") shows
what a start is doing and then goes away on its own, and the floating menu button
fades, so without a gesture there can be no way back into the menu at all.

`ml1312` added the edge swipe. `ml1217` found it was gated on `!startingScreen`,
which left the launch bubble as the single session state with no route into the
menu: the floating button is hidden there, and the bubble's own "Show game view"
only appears once `launchSlow` trips at 30 seconds. For the first half-minute of a
slow launch the only control was "Close session".

These checks pin the gesture's contract, which is easy to break invisibly: a strip
that never fires, a strip that fires in the wrong direction, or a gate that makes
the menu unreachable exactly when it is needed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "app/Madeira/Library.swift"
CONTENT = ROOT / "app/Madeira/ContentView.swift"
CATALOG = ROOT / "app/Madeira/ConfigCatalog.generated.swift"

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def body_of(text: str, signature: str) -> str:
    start = text.find(signature)
    if start < 0:
        return ""
    depth = 0
    seen = False
    for index in range(start, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
            seen = True
        elif char == "}":
            depth -= 1
            if seen and depth == 0:
                return text[start:index + 1]
    return text[start:]


def main() -> int:
    library = LIBRARY.read_text()
    content = CONTENT.read_text()
    catalog = CATALOG.read_text()

    menu = body_of(library, "struct LibraryEdgeMenu")
    check(menu != "", "LibraryEdgeMenu is gone; with no back button there is then "
                      "no way into the menu once the floating button fades")
    if not menu:
        print("FAIL: 1 check(s)\n  - LibraryEdgeMenu missing")
        return 1

    # 1. Both edges, so it works whichever hand is holding the phone.
    check(menu.count("strip(") >= 3,  # the definition plus two calls
          "the menu must have a strip on each edge")
    check("fromLeadingEdge: true" in menu and "fromLeadingEdge: false" in menu,
          "both edges must be covered")

    # 2. Direction: inward only, so a swipe back out never opens the menu.
    check("fromLeadingEdge ? dx > 0 : dx < 0" in menu,
          "each strip must require an inward swipe")
    check("abs(dx) > abs(dy)" in menu,
          "a mostly-vertical drag must not count, or scrolling opens the menu")
    check(re.search(r"travel: CGFloat = \d+", menu) is not None,
          "the travel threshold must be a named constant")
    check(re.search(r"abs\(dx\) >= Self\.travel", menu) is not None,
          "the inward travel must be compared with the threshold")

    # 3. It opens the session menu, not something else.
    check("showMenu()" in menu, "the gesture must open the session menu")
    check("highPriorityGesture" in menu,
          "the strip must win over the game surface's own gestures")

    # 4. Width comes from config and is clamped, so a bad value cannot eat the
    #    screen or the game's own edge controls.
    check('MadeiraConfig.get("edge-menu-width")' in menu,
          "the strip width must be configurable")
    check("viewport.width / 4" in menu,
          "the strip width must be clamped to a quarter of the viewport")

    # 5. ml1217: reachable in every session state. A `!startingScreen` guard here
    #    is what made the bubble unreachable.
    mount = ""
    for match in re.finditer(r"if ([^\n]*)\bedgeMenu\b", library):
        mount = match.group(0)
    check(mount != "", "the edge menu is never mounted")
    check("startingScreen" not in mount,
          "the edge menu must not be gated on startingScreen: the launch bubble is "
          "then the one state with no way into the menu")
    check("model.menu" in mount,
          "the edge menu must be absent while the menu is already open")

    # 6. The gate defaults ON: a feature nobody turns on is not a fix.
    check('ConfigOption(key: "env.MADEIRA_EDGE_MENU"' in catalog,
          "MADEIRA_EDGE_MENU must appear in the config catalog")
    gate = re.search(r'ConfigOption\(key: "env\.MADEIRA_EDGE_MENU"[^\n]*?defaultValue: "(\d+)"',
                     catalog)
    check(gate is not None and gate.group(1) != "0",
          "MADEIRA_EDGE_MENU must default on")

    # 7. The HUD -- and therefore the strips -- only exists while a session does,
    #    which is what makes removing the startingScreen guard safe.
    check(re.search(r"if session && !m\.editing \{ LibraryHUD\(\) \}", content) is not None,
          "LibraryHUD must stay gated on an active session")
    check(re.search(r"let session = library\.current != nil \|\| library\.preparing != nil",
                    content) is not None,
          "the session predicate must be the one LibraryHUD is mounted under")

    # 8. The menu is drawn above the starting screen, or the strip would be under
    #    the bubble it is meant to escape from. In a ZStack, later is on top.
    hud = body_of(library, "struct LibraryHUD")
    launch_at = hud.find("launchView(entry")
    strip_at = hud.find("LibraryEdgeMenu(viewport:")
    check(launch_at >= 0 and strip_at >= 0 and launch_at < strip_at,
          "the edge menu must be added after the starting screen, so it is on top")

    # 9. ml1217: the bubble's content can be brought back. The bubble is the only
    #    place the live log appears, and dismissing it clears both flags, so
    #    without a switch in the menu that information was unrecoverable.
    session_menu = body_of(library, "private var menu: some View")
    check(session_menu != "", "the session menu was not found")
    check(re.search(r'Toggle\("Live logs", isOn:', session_menu) is not None,
          "the session menu must be able to turn the live log back on")
    check("LogStore.shared.setDisplayActive" in session_menu,
          "turning the log on from the menu must also enable LogStore's display feed")
    check(re.search(r"if model\.liveLogs && !model\.startingScreen \{ LibraryLiveLogs",
                    hud) is not None,
          "the HUD must draw the live log outside the starting screen, which is "
          "what makes the menu switch visible")

    if failures:
        print(f"FAIL: {len(failures)} check(s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("ok: the edge swipe reaches the menu in every session state, including the bubble")
    return 0


if __name__ == "__main__":
    sys.exit(main())
