# device_540 Mesh-Stack für Theben 540er Serie

Implementierung auf Basis des
BLE-Mesh-Test-Harness (`device-540` / `mesh-gatt` / `ble-gatt-client`,
unter `lib/` eingebettet).

## Eigenschaften

- **Eine dauerhafte GATT-Proxy-Verbindung** steuert alle Mesh-Geräte
  (Group-Addressing über 0xC000).
- **Verbindung über HAs Bluetooth-Komponente**: Die Zielgeräte werden über
  den von HA verwalteten Scanner aufgelöst; in der automatischen Auswahl
  werden alle sichtbaren Kontext-Nodes nach RSSI sortiert nacheinander
  verbunden (Neuauswahl bei jedem Reconnect, Ausweichen bei belegten
  Geräten).
- **Eigener Provisioner-Slot**: Beim Entry-Start fordert HA automatisch eine
  eigene Provisioner-Adresse an (Replay-Cache des Geräts wird dafür geleert),
  damit App und HA parallel steuern können ohne Replay-Konflikte.
- **Auto-Reconnect** mit Backoff (1 s → 30 s) nach unerwartetem
  Verbindungsabbruch — jeder Versuch wählt den aktuell besten erreichbaren
  Node. Explizite Disconnects (Provisioning, Shutdown) lösen keinen
  Reconnect aus.
- **Context-Persistenz** über HA-`Store` inkl. Sequenznummern (`tx_seq`) —
  die Replay-Protection übersteht HA-Neustarts.
- **Status-Push über die Gruppen-Adresse**: Die Geräte publishen an 0xC000;
  mit dem vendor-konformen Proxy-Filter (siehe unten) kommen diese Publishes
  als Push an. Zusätzlich pollt der Coordinator (`mesh_poll_interval`).

## Einrichtung (Config-Flow)

1. Integration hinzufügen → **Bluetooth Mesh**.
2. **Stack** `device_540` wählen.
3. Mesh-Kontext hochladen — beides wird erkannt:
   - `mesh_context.json` (Test-Harness-Format, hex-codierte Keys)
   - Trim-Projektdatei (`.tpf`, Theben-Tool)
4. **Proxy-Node wählen**: Standard ist **automatisch** — es werden alle in
   Funknähe sichtbaren Nodes gegen die Namen im Kontext gematcht und nach
   RSSI sortiert nacheinander verbunden, bis ein Gerät die Verbindung
   annimmt. So wird auch ausgewichen, wenn ein Gerät bereits von einem
   anderen GATT-Client belegt ist (bei jedem Reconnect neu). Alternativ
   kann ein Gerät explizit gewählt werden; ohne Treffer erscheint ein
   Textfeld für die manuelle MAC-Eingabe.

## Entities

Je nach Composition Data der Node entstehen:

| Platform | Entity | Quelle |
|---|---|---|
| `light` | Licht (OnOff / Brightness) | Generic OnOff (0x1000), Generic Level (0x1002) |
| `sensor` | Error flag (diagnostisch, Bits als Attribute) | Vendor-Parameter 0xFE: bit0 overcurrent, bit1 inductive load, bit2 overtemperature, bit3 undervoltage circuit |
| `sensor` | Output current (mA) | Vendor-Parameter 0x13 (Register direkt in mA) |
| `number` | Minimum dimming level (0..100 %) | Vendor-Parameter 0x10, Skalierung wie die App: raw = pct/100 × 65535 (UI-Bereich der App: 1–50 %) |

> Hinweis: Der Registerwert 0xFD verhält sich invers zur Temperatur (Wert
> fällt bei Erwärmung) — laut Vendor ist es im DIMAX540 ein Grenzwert, keine
> Temperatur; das frühere Temperatur-Entity wurde entfernt.

Status-Empfang: Die Geräte publishen Status-Änderungen an die Gruppenadresse
(0xC000) — mit dem vendor-konformen Proxy-Filter (siehe oben) kommen diese
Publishes als Push an. Zusätzlich pollt der Coordinator (`mesh_poll_interval`).

Entities werden **dynamisch** erzeugt: Nach dem ersten `configure`-Lauf
(oder beim Entry-Start, wenn die Composition Data abholbar ist) werden sie
aus den Mesh-Modellen abgeleitet. Ein HA-Device pro Mesh-Node enthält alle
Entities des Nodes.

## Services

| Service | Wirkung |
|---|---|
| `theben.device_540_provision` | Provisioniert ein unprovisioniertes Gerät (`address` = BLE-MAC) und konfiguriert es (Composition, AppKey, Relay, Models). Entities werden danach automatisch angelegt. |
| `theben.device_540_configure` | Konfiguriert den aktiven Node erneut (Composition, AppKey, Relay, Models) — auch für Nachholen fehlgeschlagener Schritte. |
| `theben.device_540_reconnect` | Startet die Proxy-Verbindung neu (Reconnect-Loop). |
| `theben.device_540_disconnect` | Trennt die Proxy-Verbindung bewusst und deaktiviert den Auto-Reconnect, bis `device_540_reconnect` (oder der Reconnect-Button) genutzt wird. |

Zusätzlich legt die Integration pro Mesh-Proxy zwei Buttons an: **Reconnect** und
**Disconnect** (Geräteseite der 540-Series-Instanz).

## Optionen

| Option | Wirkung |
|---|---|
| `mesh_poll_interval` (0–3600 s) | Intervall des Status-Pollings für Licht-Elemente und Vendor-Parameter (Error Flag, Output Current, Min-Dim-Level). `0` deaktiviert das Polling (nur Push). |

## Firmware-Verhalten: Proxy-Config-Transport und Status-Empfang

Die DIMAX-540-Firmware weicht an mehreren Stellen vom Bluetooth-Mesh-Standard
ab. Die Analyse stammt aus der Provisioner-App-Quelle unter `trim/`:

1. **Proxy-Configuration läuft über verschlüsselte Netzwerk-PDUs** (nicht
   über die Klartext-Proxy-PDUs der Spec): SAR-Typ 0x02 auf der
   GATT-Characteristic, Payload im Netzwerk-PDU-Format — CTL=1, TTL=0,
   Ziel = Unassigned-Adresse (0x0000) — **verschlüsselt mit dem Proxy-Nonce**
   (Nonce-Typ 0x03, ohne CTL/TTL-Byte; `CypherTools.enc_nonce_proxy`).
   Klartext-Proxy-Config-PDUs ignoriert die Firmware stumm (kein Filter
   Status!) — genau deshalb blieb jeglicher früherer Filter-Write wirkungslos.
2. **`Add Addresses` ohne 2-Byte-Count-Feld** — die App sendet nur
   `opcode + Adressen` (`trim/ProxyConfigAddAddressToFilter.cs`).
3. **`Set Filter Type` nicht senden**: die App tut das nie, und ihre
   Filtertyp-Semantik ist gegenüber der Spec vertauscht (`trim/ProxyFilterType.cs`:
   `WHITE_LIST_FILTER = 0x00`, `BLACK_LIST_FILTER = 0x01`). Die Firmware
   antwortet mit einem (verschlüsselten) Filter Status — `type=black` in
   deren Semantik bedeutet White-List-Betrieb.
4. **Mit korrektem Transport forwarded die Firmware Gruppen-Traffic an den
   GATT-Client**: Publishes der Geräte an die Raum-Adresse (0xC000) kommen
   als Push an — inklusive gerelayter Kopien des anderen Geräts. Damit ist
   der Push-Kanal für geräteinitierte Events (Tastendruck etc.) die
   Gruppen-Publication, genau wie bei der App.

### Wie die Provisioner-App Status-Updates erhält

Die App verlässt sich nicht auf zyklisches Polling: Bei jedem Secure Network
Beacon wird die Raumadresse erneut in den Filter geschrieben und je ein
Generic OnOff/Level GET an die Raumadresse gesendet (Beacon-Takt ~10 s;
Antworten per Unicast). Statusänderungen durch Tastendruck kommen als
Gruppen-Publishes direkt per Push. HA bildet beides ab: Publication auf die
Gruppe (Push) plus Poll-Loop (`mesh_poll_interval`) für alles andere.

### Provisioner-Adressen: eigene Slots für App und HA

Die Firmware verwaltet 32 Provisioner-Adressen (0x0001, 0x03E9, 0x07D1, …).
Auf „Get next provisioner address" (Char 0x0002, Write 42/0x002A) vergibt das
Gerät die nächste freie Adresse **und leert den Replay-Cache für sie** — ein
frischer Sequenznummern-Raum. Jeder Client (App, Harness, HA) sollte seinen
eigenen Slot nutzen, sonst konkurrieren sie um dieselbe Sequenznummer und die
Geräte verwerfen Nachrichten stumm als Replay.

HA fordert beim Entry-Start automatisch eine eigene Adresse an
(`_async_ensure_provisioner_slot`) und persistiert sie; der Harness macht
dasselbe nach `load_tpf`/`get_address`. Nach einem TPF-Import muss der
Import also nicht manuell nachbehandelt werden.

## Architektur

```
custom_components/theben/device_540/
├── __init__.py        # docstring
├── coordinator.py     # Device540MeshCoordinator (Verbindung, Services, Store)
├── context_import.py  # mesh_context.json / TPF → MeshContext-Schema
├── light.py           # Light-Entities
├── sensor.py          # Error-Flag- und Output-Current-Sensor
├── number.py          # Minimum-Dimming-Level
└── lib/               # vendored: device_540, mesh_gatt, ble_gatt_client
```

Die Stack-Bibliotheken sind unter `lib/` vendiert und werden über
`sys.path` eingebunden; HA liefert `bleak` selbst (kein eigenes Pinning).

## Technische Hinweise

- Beim Entry-Start holt der Coordinator für jeden Node die Composition Data
  (Entities hängen davon ab). TPF-Importe enthalten sie bereits: `_parse_tpf`
  baut `composition_data` direkt aus den TPF-Elements (inkl. aller
  SIG-/Vendor-Modelle) — kein Geräte-Roundtrip nötig, Entities und
  `publication_get` funktionieren sofort. Kompositionen werden zusätzlich in
  `mesh_context.json` mitgespeichert; ein Context aus einer älteren Datei
  ohne Composition Data wird automatisch nachgeholt.
- TPF-Projektdateien lassen sich ohne Gerätekontakt in das
  `mesh_context.json`-Schema konvertieren: Harness-Befehl
  `convert_tpf [quelle.tpf] [ziel.json]` (läuft über `MeshContext`, also
  exakt das Schema von `save_context`).
- Nach jedem gesendeten Mesh-Kommando wird der Context (inkl. `tx_seq`)
  persistiert.
- Alle ausgehenden Mesh-Nachrichten laufen über einen Serialize-Lock mit
  0,5 s Mindestabstand (`SEND_GAP_S` im Coordinator): Parallel gesendete
  Nachrichten-Bursts (z. B. die parallelen Initial-Leses aller Entities
  nach dem Connect) lassen die Firmware die GATT-Verbindung trennen.
- Disconnect-Callbacks während einer laufenden Connect-Sequenz werden
  ignoriert (die `establish_connection`-Retries erzeugen sonst Störe-Callbacks,
  die den frisch aufgebauten Connect abreißen).
- Der Secure Network Beacon kommt nur **einmal pro Verbindung**; wird der
  Kontext nach dem Connect geladen ( andere Keys als beim Beacon), setzt HA
  den Proxy-Filter über `apply_proxy_filter()` explizit
  (`_async_ensure_provisioner_slot`).
- `custom_components.theben` im Log auf `debug` stellen, um Connect-,
  Composition- und Provisioning-Abläufe zu verfolgen.
