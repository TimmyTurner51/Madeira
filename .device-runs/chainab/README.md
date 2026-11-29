# chained-growth A/B, 2026-11-29

Three arms, all with the same installed FEX (ml1449) unless noted.

| arm | FEX_CHAIN_GROWTH | rollover line | presents | outcome |
|-----|------------------|---------------|----------|---------|
| chain ON  (ml1448) | unset | `chain=16MB -> 48MB -> 80MB`, prev_use=9..20 | 0 | died ~36 s, BRK 0xb001, x18=0 |
| chain OFF (ml1449) | 0     | `chain=OFF`, prev_use=9..68 | 0 | died ~36 s, BRK 0xb001, x18=0 |
| retry A   (ml1449) | 0     | `chain=OFF` | **7948** | ran ~9 min, presented frames, app gone at end |

Conclusion: the chain is NOT what kills the run -- arms 1 and 2 fail identically with it on and
off. The death is intermittent and state-dependent, because arm 3 with the same binary and the
same switch ran for nine minutes. The x18=0 / BRK 0xb001 path is worth fixing but it is a race,
not a deterministic regression from 0004 or from the component-precedence fix.

## Lost evidence
Arm 3's full log is gone: madeira-log.txt is only reachable through HouseArrest while
LiveContainer is alive, and the app had exited by the time the pull was attempted
(afc-pull: "Event loop is closed"). Only the 20-line summary in
retain-armA-7948presents-SUMMARY-TRUNCATED.txt survives.

Rule from this: pull AND archive the log while the session is live. Do not defer it.
