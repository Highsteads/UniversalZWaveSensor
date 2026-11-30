---
title: Version history
nav_order: 10
---

# Version history

The newest version is at the top.

## 5.18.1 — 30 November 2026

Housekeeping only: nothing changes in how the plugin works. The test files moved out of the plugin bundle into the repository's tests folder, so the bundle holds only what Indigo runs.

## 5.18 — 1 November 2026

- **A device's main on/off state follows only its own kind of report.** Every one of the plugin's devices has a main on/off state, which is what a trigger on "Primary state changes" watches. Every report the plugin decoded used to set it on every device made for that sensor. So a **Contact** device sharing a sensor with a siren showed the door shut when the siren went quiet, and a **Lock** device could be switched by a door contact. Now each report sets it only where it is that device's job:

  | Report | Sets the main state of |
  |---|---|
  | Motion, intrusion, glass break | Motion |
  | Door or window, garage door | Contact |
  | Lock or unlock | Lock |
  | Switch on or off, dimmer level | Plug / Relay, Energy Monitor |
  | Scene buttons | Scene |
  | Water, smoke, CO, gas, siren, mains power, tamper | Generic only |

  A **Generic Sensor** still follows every report. Each report's own state, such as **Contact** or **Siren Active**, still updates on every device that has it.
- **Older sensors are unaffected.** A "Basic" report, or an on/off report that does not say what kind it is, still sets every device's main state. Older motion and door sensors use these as their only report.
- If you have a trigger on the main on/off state of a device that relied on a report of another kind, point it at that report's own state instead, for example **Siren Active** or **Contact**.

## 5.17 — 1 November 2026

- **"All clear" clears only what has ended.** When a motion sensor's motion stops, or its cover is put back, it sends an "all clear" that says which of the two has ended. The plugin ignored that and cleared both, so motion ending also cleared a **Tamper** that was still active. Now only the event named is cleared. An "all clear" that names nothing, which some older sensors send, still clears both.
- **A door sensor is not opened or closed by motion or tamper.** Some devices report a door contact as well as motion or tamper. Those motion and tamper reports used to switch the main on/off state of every device on the same sensor, so a tamper clearing could show an open door as closed. Motion and tamper reports now change the main on/off state only on a **Motion** or **Generic** device. The **Motion** and **Tamper** states themselves still update on every device that has them.

## 5.16 — 1 November 2026

- **Sensor readings are filed under the right name.** A sensor says what kind of reading it is sending with a code number, and two of the plugin's lookup tables had several codes wrong:
  - From a sensor using the older on/off (binary) report, a **water leak** set **Tamper** instead of **Water Leak**, and a **tamper** (the cover being removed) set **Motion**. A CO2 alarm set **Water Leak**, and aux and tilt reports set **Motion**.
  - Among measured readings, temperature, light, power, humidity and pressure were right, but most of the rest were not: **current** was stored as power in watts, **voltage** as CO2, **CO2** as UV index, and so on.
  - Both tables now follow the Z-Wave standard. Check any trigger you built on one of the affected states, because it will now see the reading it was meant to.
- A reading the plugin has no state for, such as dew point or weight, is now reported in the Event Log as unknown rather than being stored in an unrelated state. A binary report the plugin has no state for (CO2, heat, freeze, aux, tilt, glass break) changes only the device's on/off state.
- Voltage and current sent in millivolts or milliamps are stored in volts and amps, so the states keep one unit. A thermostat's target temperature sent in Fahrenheit is converted like any other temperature.

## 5.15 — 27 September 2026

- A sensor's **Online** state now shows online as soon as the plugin starts the device, and again every time the sensor reports. Before, it only changed when a sensor went quiet or came back, so a sensor that had never gone quiet could be listed as offline in **Show Status**. A sensor still shows offline when it has sent nothing for longer than the **Stale threshold**.
- One of the sample messages in **Simulate Z-Wave Report** was labelled "motion cleared" when it actually means motion seen. It now shows the right message for motion cleared.
- The old manual that came inside the plugin has gone. It was out of date, and this guide replaces it.
- On a lock that reports its latch, **Latch Closed** showed the opposite of the truth, saying closed when the latch was open and open when it was closed. It now matches the lock.
- If the **Stale threshold** or **Low-battery warning at** setting ever holds something that is not a number, the plugin now warns you in the Event Log and uses 24 hours or 20%, where before it could fail to start.

## 5.14 — 7 September 2026

The plugin's settings window was wider than the screen allowed, so the help text beside each setting was cut off part-way. The help now sits in its own lines, which wrap to fit. No setting or behaviour changed.

## 5.13 — 21 July 2026

Behind-the-scenes tidying of the code shared with my other plugins. Log lines can no longer come out with the time printed twice.

## 5.12 — 17 July 2026

- New **Run Parser Self-Test** menu item, which checks the plugin reads fourteen sample messages correctly, without any hardware.
- New **Show Status** menu item, which writes a line for every device to the Event Log.
- New **Low-battery warning at** setting, where it used to be fixed at 20%.
- **Stale threshold** can be set to 7 or 14 days, for sensors that report rarely.
- An Energy Monitor or Plug / Relay shows its power in the device list, rather than jumping between power, energy, voltage and current as each arrived.

## 5.11 — 17 July 2026

More checks in the plugin's own test suite, covering locks, plugs, thermostats, scene buttons and wrapped messages. Nothing changed for users.

## 5.10 — 17 July 2026

- The check for quiet sensors carries on after an error, rather than stopping until the plugin is restarted.
- A problem reading a message for one device no longer stops other devices on the same sensor getting it.
- A stray battery message can no longer cause an error on a Plug / Relay.
- A lock message that carries no user code is no longer mistaken for one that does.
- Turning off **Enable stale device detection** sets any device left marked offline back to online.
- The long block of details the plugin wrote to the log at start-up has moved to **Show Plugin Info**.

## 5.9 — 12 June 2026

- Newer secure devices, and some older ones, wrap their messages in an extra layer. The plugin now unwraps them, where before it dropped them.
- **Endpoint ID** now matches the part of the sensor a message came from. Before, messages from a sensor input on a relay, such as the Zooz ZEN51, ZEN52 and ZEN58, were dropped.
- Relays that send their switch changes as commands, rather than as reports, now update the device.
- Garage door and gate openers show open, closed, opening, closing, stopped and how far open.

## 5.8 — 25 May 2026

A device only restarts when you change its native device, its Endpoint ID or its Sensor Type, not whenever anything about it changes.

## 5.7 — 23 May 2026

Every log line starts with the time to the thousandth of a second, with a menu item to turn that off.

## 5.6 — 10 May 2026

- Reads more kinds of message: thermostat mode, operating state and setpoints, older scene buttons, firmware version, a device saying it has news, and a device reporting it has been reset.
- New readings for power, atmospheric pressure, a thermostat's target temperature and PM2.5.
- Understands more alarms: heat, system faults, appliances, health, sirens, water valves, weather and gas.
- The Generic Sensor gained the matching readings.

## 5.5 — 4 May 2026

Fixed an error on Plug / Relay devices, which have no Status reading, when the plugin tried to set one.

## 5.4 — 4 May 2026

New **Generate Indigo Support Report** menu item, and **Show Plugin Info**.

## 5.3 — 4 May 2026

Plug / Relay devices no longer carry battery readings, as they run from the mains.

## 5.2 — 4 May 2026

- New **Plug / Relay** model, which you can switch on and off, with power and energy readings. It starts with the same on or off as Indigo's own device.
- The battery level shows properly in Indigo's list of device states.
- The **Native Indigo Z-Wave Device** list only shows Z-Wave devices.
- Fixed a fault that could make a device restart over and over when it started.

## 5.1 — 4 May 2026

Each model now carries only the readings that suit it, rather than every model carrying every reading.

## 5.0 — 3 May 2026

- New **Lock** model, with locked or unlocked, bolt, latch and the user code number.
- New **Scene Controller** model, with the button and how it was pressed.
- New **Battery Sensor** model, and a **Battery Low** reading on every device.
- Locks locked or unlocked by hand, keypad, remote or automatically, intrusion and glass breaking are all recognised.
- Gas and water meters, and air speed, air flow, VOC and soil moisture readings.

## 4.0 — 22 March 2026

Energy monitors show voltage and current as well as power and energy.

## 3.9 — 22 March 2026

The plugin's version shows properly in Indigo, and details of the plugin are written to the log at start-up.

## 3.8 — 22 March 2026

Sensors that report motion in both the older and the newer way no longer write it to the log twice.

## 3.7 — 22 March 2026

A reading is only written to the Event Log against the device it belongs to, so the log is much quieter.

## 3.6 — 22 March 2026

A device's device-list line is set correctly as soon as the plugin starts.

## 3.5 — 22 March 2026

Motion no longer overwrites the device-list line on a temperature or light device made from the same sensor.

## 3.4 — 22 March 2026

Fixed motion being shown as clear when some sensors reported it as seen, and recognised another way sensors report motion.

## 3.3 — 22 March 2026

Fixed messages arriving from Indigo not being read.

## 3.2 — 22 March 2026

You always choose the device Indigo made for the sensor, rather than typing in a node number.

## 3.1 — 22 March 2026

The plugin hears messages from sensors Indigo already has a device for, which is what lets it sit alongside Indigo's own device. It also copes with older sensors that send parts of their alarm messages in a different order.

## 3.0 — 21 March 2026

Sensors with several parts, warnings for sensors that go quiet, the choice of Celsius or Fahrenheit, and the wake-up interval of battery sensors. The Simulate window stays open after each message.

## 2.2 — 21 March 2026

New **Simulate Z-Wave Report** menu item.

## 2.1 — 21 March 2026

A warning when you made a device for a sensor Indigo already looks after. Version 3.1 removed it, when the plugin learnt to work alongside Indigo's own devices.

## 2.0 — 21 March 2026

The plugin reads the sensor's messages itself, rather than copying readings from Indigo's own devices.

## 1.5 — 21 March 2026

The first version published on GitHub.

## 1.0 — 20 March 2026

The first version.
