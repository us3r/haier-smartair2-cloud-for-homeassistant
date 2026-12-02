# Haier SmartAir2 for Home Assistant

Unofficial Home Assistant integration for **legacy Haier air conditioners** — the
ones paired with the old **SmartAir2** app (not hOn). It gives you native `climate`
entities, controlled either through the Haier cloud or directly over your LAN,
picked per device for whatever works.

> **Why this exists:** newer Haier units use the *hOn* app (well supported by
> [Andre0512/hon](https://github.com/Andre0512/hon)). Older units use *SmartAir2*,
> which hOn can't talk to. Their Wi-Fi dongles come in two flavours: some speak a
> plaintext protocol on the LAN, while others use encrypted USS. The integration
> supports SmartAir2 cloud control, plaintext LAN control and, on this branch,
> encrypted LAN status and compact12 controls over USS.

## Features

- Native `climate` entities (target temp, HVAC mode, fan speed, on/off)
- Room-temperature sensor per unit
- **Hybrid transport, chosen per device:**
  - **Cloud** — MQTT gateway (`gw-gea-*.haieriot.net`), for encrypted-dongle units
  - **Local** — direct TCP `56800`, for plaintext-dongle units (instant, no internet)
- Fan selector with `auto / low / medium / high`, plus **quiet** (super-silent) on
  both generations and **turbo** on units that expose it (V2 only so far)
- Vertical louvre (swing on/off) on V2 units
- Config UI: e-mail, password, region, and an optional per-device local IP mapping
- Options flow to change region / local mapping without re-adding

## Supported devices

| Generation | Example | Transport | Status |
|---|---|---|---|
| **V2** (`typeIdentifier` ≤ 32 chars) | wall units w/ encrypted dongle | Cloud | **Full** — target, mode, fan, quiet/turbo, swing (up/down), current temp |
| **V3** (`typeIdentifier` > 32 chars) | older plaintext dongle | Local | **Experimental** — target temp, power, mode, fan speed and quiet confirmed against the remote; no turbo on this generation. Calibrated on a single unit |

If your V3 unit reports the wrong mode/fan, please open an issue with a status
frame dump — the byte layout can then be calibrated for more models.

On V3 the mode and the fan speed share one status byte (high and low nibble of
`byte[2]`), and quiet is a flag in `byte[5]`. Enabling quiet makes the unit reset
the speed to auto on its own, so quiet and a fixed speed are mutually exclusive.

## Encrypted LAN support (in development)

A read-only prototype verified encrypted USS on a European SmartAir2 module
running firmware `R_1.0.00/e_2.5.14` with its original Wi-Fi module. Discovery
reported `UHOME_OVERSEAS_AC`, and the module accepted the USS v2 handshake on
TCP `56800`.

The prototype obtained the per-device key through the authenticated SmartAir2
MQTT gateway. Using the saved key, it decoded power state, room temperature,
and target temperature over the LAN after Internet access was blocked for the
module. That read required no cloud login.

On this development branch, add **Haier SmartAir2** in Home Assistant and choose
**Encrypted LAN status (USS)**. Enter the key manually, or sign in to a European
SmartAir2 account to fetch the key for one of its devices. Both paths ask for the
module's LAN IP and verify a local status read. The Internet access choice
provides guidance for setting a firewall rule and does not change networking. The separate USS
entry reports power, room temperature, and target temperature as sensors.
Modules with a recognized `compact12` report also get a climate entity for
power, target temperature, HVAC mode, fan speed and vertical swing. This
control path is experimental. It preserves the other settings from a current
report, then reads the device again to confirm the requested changes.

### Hardware verification

On the European `R_1.0.00/e_2.5.14` module, the branch's USS client changed
the setpoint from 24 °C to 25 °C over LAN with Internet access blocked for
the module. A separate status read confirmed 25 °C and that the unit was off.
The client then restored 24 °C and verified that the unit was still off.
The write and readback used the saved key without contacting SmartAir2.

Power commands, other controls, and the Home Assistant UI still need live
testing. Recovery after a power cycle with the module's Internet access
blocked also remains unverified.

### Key storage and account setup

Home Assistant stores the key with the config entry, so treat backups and
configuration storage as sensitive. The entry uses LAN only.

The **SmartAir2 account** setup continues to provide cloud and plaintext
control. When the module rotates its local key, the USS entry offers the same
two key options again. **Reconfigure** on the USS entry changes the module's IP
address or key the same two ways (an empty key keeps the stored one). Account credentials and the temporary token used in the
USS flow are kept in memory during the flow and are not saved to the entry.

The vendored MIT-licensed USS library comes from
[enapt/haismart-local at 6e15b9c](https://github.com/enapt/haismart-local/tree/6e15b9c866de659661597dc1c0d8dbd74729b84b).
Local changes to the vendored copy are listed in
[`custom_components/haier_smartair2/_vendor/PATCHES.md`](custom_components/haier_smartair2/_vendor/PATCHES.md).

## Installation

### HACS (recommended)

1. HACS, three-dot menu, **Custom repositories**
2. Add `https://github.com/us3r/haier-smartair2-cloud-for-homeassistant`, category **Integration**.
   This fork is the one with the encrypted LAN (USS) mode; the upstream repository does not have it.
3. Install **Haier SmartAir2**, then restart Home Assistant

The encrypted LAN mode is in beta: it ships only in the
[v0.2.0-beta2](https://github.com/us3r/haier-smartair2-cloud-for-homeassistant/releases/tag/v0.2.0-beta2)
pre-release. To get it, choose that version in the HACS download dialog (pre-releases must be
shown for this repository). Stable releases (0.1.x) contain the cloud mode and the plaintext LAN mode only.

Tested so far on one module with firmware `e_2.5.14`. If you try it on another module, please
[open an issue](https://github.com/us3r/haier-smartair2-cloud-for-homeassistant/issues) with the
module firmware version and whether the status read and a setpoint change worked.

### Manual

Copy `custom_components/haier_smartair2/` into your HA `config/custom_components/`
directory and restart.

## Configuration

Settings → Devices & Services → **Add Integration** → *Haier SmartAir2*:

- **E-mail / Password** — your SmartAir2 account
- **Region** — gateway region (only **Europe** is confirmed; US/Asia are best-guess)
- **Local devices** *(optional)* — `MAC:IP` pairs, comma-separated, for units you
  want controlled over the LAN. Example: `04FA835AE2BD:192.168.1.50`

Devices not listed under *Local devices* (or whose local port refuses a plaintext
session) fall back to cloud control automatically.

You can change region and the local mapping later via **Configure** on the
integration — no need to remove and re-add it. Note: switching a device between
cloud and local may change its `entity_id` (a `_local` suffix can appear), so
re-check any dashboard cards that reference it.

## How it works (short version)

The cloud path reproduces the uSDK gateway handshake: REST login → `master-gw`
request → MQTT 3.1 CONNECT with AES-signed credentials → device registration →
EPP frames tunnelled over MQTT. The local path wraps the same smartair2 frames in
the 80-byte LAN envelope over TCP `56800`. No app, no root, no vendor SDK binary.

## Limitations & notes

- Only **SmartAir2** accounts (`uhome.haieriot.net`, overseas platform). Not hOn,
  not the China cloud.
- The cloud access token is short-lived and refreshed automatically; a device that
  keeps its cloud link intermittently (some older dongles) is more reliable locally.
- If a locally-controlled unit flickers to *unavailable*, check that the SmartAir2
  phone app isn't holding the unit's single local connection at the same time.

## Changelog

- **0.1.4** — faster Home Assistant startup: the local read/keep-alive loops and all
  reconnects run as background tasks, a 10 s timeout on the local TCP connect (an
  offline unit falls back to cloud instead of stalling setup), and the cloud TLS
  context no longer loads the CA store inside the event loop
- **0.1.3** — vertical louvre (swing) on V2 units
- **0.1.2** — V3 fan speed and quiet mode calibrated against the remote

## Credits

Built on top of the pioneering reverse-engineering work of **Piotr Stadnicki**
([fastfend](https://github.com/fastfend)), whose `HaierACBridge` and
`homebridge-haieracbridge-platform` first mapped the SmartAir2 cloud, and the
[ESPHome Haier](https://esphome.io/components/climate/haier/) / `paveldn/HaierProtocol`
work that documented the on-wire frame format.

## Disclaimer

This is an **unofficial** integration, not affiliated with, endorsed by, or
supported by Haier. It talks to a private API/protocol reconstructed by reverse
engineering. Use at your own risk. Names and trademarks belong to their owners.

## License

[MIT](LICENSE)
