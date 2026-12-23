---
id: fix-no-internet
name: Fix no internet on Windows
description: Restore connectivity after Wi-Fi or ethernet stops working using the standard Windows network reset sequence
trigger: no internet, wifi not working, cannot connect, limited connectivity, network problems, dns problems, internet down
created: 2026-12-19T00:00:00
updated: 2026-12-19T00:00:00
version: 1
uses: 0
successes: 0
tags: network, windows, fix
---

## Steps
1. Diagnose first: `ipconfig /all` plus `ping 1.1.1.1` and `ping google.com` - if ping by IP works but names fail, it is DNS only.
2. Release and renew the lease: `ipconfig /release` then `ipconfig /renew`.
3. Flush the DNS cache: `ipconfig /flushdns`.
4. Reset Winsock: `netsh winsock reset`.
5. Reset the IP stack: `netsh int ip reset`.
6. If DNS was the problem, set reliable servers (adapter name from step 1): `netsh interface ip set dns "Wi-Fi" static 1.1.1.1` and `netsh interface ip add dns "Wi-Fi" 8.8.8.8 index=2`.
7. Tell the user a reboot is required for the winsock reset, then verify with `ping 1.1.1.1` and one real HTTPS request.
8. Only if it still fails: check the adapter in Device Manager and `netsh wlan show drivers` before touching any driver.

## Notes
- Do not disable or reinstall the adapter as a first move - resets are reversible, driver changes are not.
