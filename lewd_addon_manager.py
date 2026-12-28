"""LEWD Addon Manager - MO2 plugin.

Lean LEWD mods (e.g. the Croatia Pack) ship only the guns. Extras (camos, baked scopes, HQ textures, LEWD ASS parts,
icons...) are separate zips on GitHub Releases, listed in one manifest (index.json). This plugin:
  - reads the manifest (setting "manifest_url"; https:// or file://)
  - finds installed LEWD mods by the lewd_addon.json at their mod root (fallback: the manifest's "detect" rule)
  - downloads the picked addons + their requirements, checks sha256, installs each as its own MO2 mod right after
    the mod it belongs to, and enables it
  - after a FOMOD install, picks up the addons the player ticked: the FOMOD drops empty marker files
    <mod>/lewd_addons/want/<addon id> and the plugin offers to download those.

Tools menu -> "LEWD Addons". Install: copy this file into <MO2>/plugins/ and restart MO2.

Manifest (index.json):
{
  "schema": 1,
  "plugin": {"version": "0.1.0", "url": "...lewd_addon_manager.py", "sha256": "..."},
  "addons": [
    {"id": "croatia.camos", "name": "Camos", "pack": "LEWD Croatia Pack", "version": "2.1",
     "mod_name": "LEWD Croatia Pack - Camos", "url": "https://.../croatia.camos-2.1.zip", "sha256": "...",
     "size": 812345678, "description": "...",
     "requires": [{"id": "croatia.base", "min": "2.1"}, {"id": "lewd.camo", "min": "1.0"}],
     "after": "croatia.base",
     "replaces": ["old.mod"],                             (optional: ids of older mods to untick when this is installed;
                                                           give each its own entry with "detect")
     "detect": {"file": "gamedata/configs/..."}           (optional, for mods without lewd_addon.json; with the
                "sha256" of that file in the newest version, a mod with another version of it is shown as "different version";
                "known": {"sha256 of that file in an older release": "its version"} makes those copies normal updates;
                "max_files": 200 = a mod with more files than that only bundles the addon and is not taken for it)
    }, ...]
}
An entry without "url" is for detection/requirements only. With a "page" (e.g. a mod published on ModDB) the plugin
also tells players who have the mod about a newer "version" and opens that page.
"banner": {"url": "...jpg", "sha256": "..."} is the picture at the top of the window, 1640x320 pixels.
"moddb_downloads": 1234 in an addon's entry (typed in by hand from its ModDB page) is added to its GitHub downloads.
"links": [{"name": "Discord (GAMMA)", "url": "https://..."}, ...] is the row of links under the list.
"exes": {"url": "...lewd-exes.json"} at the top level turns on the LEWD Modded Exes offer for everybody. Without it only
testers and people who set exes_manifest_url themselves see the exes.

LEWD Modded Exes (0.4.0): the engine fork from github.com/l4u6h1n6lun4t1c/lewd-modded-exe. Its releases carry
lewd-exes.json {version, zip, files: {relative path: sha256}}. The plugin installs the exes into <game>/bin_lewd
(never into bin/), the release's db/ gamedata into the mod "Modded Exes - LEWD" at the lowest priority, keeps the
previous build as bin_lewd.prev for rollback, and starts bin_lewd/X.exe whenever MO2 is about to start bin/X.exe.
"""
import datetime
import hashlib
import html
import itertools
import json
import os
import re
import subprocess
import shutil
import ssl
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

__version__ = "0.8.2"
DEFAULT_MANIFEST = "https://raw.githubusercontent.com/l4u6h1n6lun4t1c/lewd-addons/main/index.json"
# the same file through GitHub's API: at most 1 minute old instead of 5, but only 60 requests an hour, so only for Refresh
FRESH_MANIFEST = "https://api.github.com/repos/l4u6h1n6lun4t1c/lewd-addons/contents/index.json?ref=main"
RELEASES = "https://api.github.com/repos/l4u6h1n6lun4t1c/lewd-addons/releases?per_page=100"  # has the download counts
OLD_MANIFESTS = ("https://github.com/l4u6h1n6lun4t1c/lewd-addons/releases/latest/download/index.json",)  # until 0.4.0
EXES_MANIFEST = "https://github.com/l4u6h1n6lun4t1c/lewd-modded-exe/releases/latest/download/lewd-exes.json"
NEW_DAYS = 14  # how long a mod counts as new after its "added" date
NEW_COLOR = "#e88b1a"  # readable on light and dark themes
BANNER_WIDTH = 820  # on screen; the picture has twice as many pixels
EXES_BIN = "bin_lewd"
EXES_DB = "lewd_db"  # inside bin_lewd: the gamedata that belongs to that build
STAGING_REPO = "l4u6h1n6lun4t1c/lewd-staging"  # private: test builds, visible to testers only
EXES_MOD = "Modded Exes - LEWD"
ID_FILE = "lewd_addon.json"
WANT_DIR = ("lewd_addons", "want")
UA = "LEWD-Addon-Manager/" + __version__
GITHUB_HOSTS = ("github.com", "api.github.com", "raw.githubusercontent.com", "release-assets.githubusercontent.com",
                "objects.githubusercontent.com")
CERT_HELP = """This PC could not check that it is really talking to GitHub, so nothing was downloaded.

What usually helps:
1. Check that the date and time of Windows are right.
2. Open https://github.com once in Microsoft Edge, then try again.
3. Antivirus programs that scan HTTPS traffic can cause this too. Switch that option off and try again.

You can also download everything by hand:
https://github.com/l4u6h1n6lun4t1c/lewd-addons/releases

(%s)"""


# Public root certificates of the companies that sign GitHub's addresses (Sectigo/USERTrust, Let's Encrypt, DigiCert), as
# shipped in Mozilla's list. Used in addition to the ones in Windows.
GITHUB_ROOTS = """
-----BEGIN CERTIFICATE-----
MIICjzCCAhWgAwIBAgIQXIuZxVqUxdJxVt7NiYDMJjAKBggqhkjOPQQDAzCBiDEL
MAkGA1UEBhMCVVMxEzARBgNVBAgTCk5ldyBKZXJzZXkxFDASBgNVBAcTC0plcnNl
eSBDaXR5MR4wHAYDVQQKExVUaGUgVVNFUlRSVVNUIE5ldHdvcmsxLjAsBgNVBAMT
JVVTRVJUcnVzdCBFQ0MgQ2VydGlmaWNhdGlvbiBBdXRob3JpdHkwHhcNMTAwMjAx
MDAwMDAwWhcNMzgwMTE4MjM1OTU5WjCBiDELMAkGA1UEBhMCVVMxEzARBgNVBAgT
Ck5ldyBKZXJzZXkxFDASBgNVBAcTC0plcnNleSBDaXR5MR4wHAYDVQQKExVUaGUg
VVNFUlRSVVNUIE5ldHdvcmsxLjAsBgNVBAMTJVVTRVJUcnVzdCBFQ0MgQ2VydGlm
aWNhdGlvbiBBdXRob3JpdHkwdjAQBgcqhkjOPQIBBgUrgQQAIgNiAAQarFRaqflo
I+d61SRvU8Za2EurxtW20eZzca7dnNYMYf3boIkDuAUU7FfO7l0/4iGzzvfUinng
o4N+LZfQYcTxmdwlkWOrfzCjtHDix6EznPO/LlxTsV+zfTJ/ijTjeXmjQjBAMB0G
A1UdDgQWBBQ64QmG1M8ZwpZ2dEl23OA1xmNjmjAOBgNVHQ8BAf8EBAMCAQYwDwYD
VR0TAQH/BAUwAwEB/zAKBggqhkjOPQQDAwNoADBlAjA2Z6EWCNzklwBBHU6+4WMB
zzuqQhFkoJ2UOQIReVx7Hfpkue4WQrO/isIJxOzksU0CMQDpKmFHjFJKS04YcPbW
RNZu9YO6bVi9JNlWSOrvxKJGgYhqOkbRqZtNyWHa0V1Xahg=
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIIF3jCCA8agAwIBAgIQAf1tMPyjylGoG7xkDjUDLTANBgkqhkiG9w0BAQwFADCB
iDELMAkGA1UEBhMCVVMxEzARBgNVBAgTCk5ldyBKZXJzZXkxFDASBgNVBAcTC0pl
cnNleSBDaXR5MR4wHAYDVQQKExVUaGUgVVNFUlRSVVNUIE5ldHdvcmsxLjAsBgNV
BAMTJVVTRVJUcnVzdCBSU0EgQ2VydGlmaWNhdGlvbiBBdXRob3JpdHkwHhcNMTAw
MjAxMDAwMDAwWhcNMzgwMTE4MjM1OTU5WjCBiDELMAkGA1UEBhMCVVMxEzARBgNV
BAgTCk5ldyBKZXJzZXkxFDASBgNVBAcTC0plcnNleSBDaXR5MR4wHAYDVQQKExVU
aGUgVVNFUlRSVVNUIE5ldHdvcmsxLjAsBgNVBAMTJVVTRVJUcnVzdCBSU0EgQ2Vy
dGlmaWNhdGlvbiBBdXRob3JpdHkwggIiMA0GCSqGSIb3DQEBAQUAA4ICDwAwggIK
AoICAQCAEmUXNg7D2wiz0KxXDXbtzSfTTK1Qg2HiqiBNCS1kCdzOiZ/MPans9s/B
3PHTsdZ7NygRK0faOca8Ohm0X6a9fZ2jY0K2dvKpOyuR+OJv0OwWIJAJPuLodMkY
tJHUYmTbf6MG8YgYapAiPLz+E/CHFHv25B+O1ORRxhFnRghRy4YUVD+8M/5+bJz/
Fp0YvVGONaanZshyZ9shZrHUm3gDwFA66Mzw3LyeTP6vBZY1H1dat//O+T23LLb2
VN3I5xI6Ta5MirdcmrS3ID3KfyI0rn47aGYBROcBTkZTmzNg95S+UzeQc0PzMsNT
79uq/nROacdrjGCT3sTHDN/hMq7MkztReJVni+49Vv4M0GkPGw/zJSZrM233bkf6
c0Plfg6lZrEpfDKEY1WJxA3Bk1QwGROs0303p+tdOmw1XNtB1xLaqUkL39iAigmT
Yo61Zs8liM2EuLE/pDkP2QKe6xJMlXzzawWpXhaDzLhn4ugTncxbgtNMs+1b/97l
c6wjOy0AvzVVdAlJ2ElYGn+SNuZRkg7zJn0cTRe8yexDJtC/QV9AqURE9JnnV4ee
UB9XVKg+/XRjL7FQZQnmWEIuQxpMtPAlR1n6BB6T1CZGSlCBst6+eLf8ZxXhyVeE
Hg9j1uliutZfVS7qXMYoCAQlObgOK6nyTJccBz8NUvXt7y+CDwIDAQABo0IwQDAd
BgNVHQ4EFgQUU3m/WqorSs9UgOHYm8Cd8rIDZsswDgYDVR0PAQH/BAQDAgEGMA8G
A1UdEwEB/wQFMAMBAf8wDQYJKoZIhvcNAQEMBQADggIBAFzUfA3P9wF9QZllDHPF
Up/L+M+ZBn8b2kMVn54CVVeWFPFSPCeHlCjtHzoBN6J2/FNQwISbxmtOuowhT6KO
VWKR82kV2LyI48SqC/3vqOlLVSoGIG1VeCkZ7l8wXEskEVX/JJpuXior7gtNn3/3
ATiUFJVDBwn7YKnuHKsSjKCaXqeYalltiz8I+8jRRa8YFWSQEg9zKC7F4iRO/Fjs
8PRF/iKz6y+O0tlFYQXBl2+odnKPi4w2r78NBc5xjeambx9spnFixdjQg3IM8WcR
iQycE0xyNN+81XHfqnHd4blsjDwSXWXavVcStkNr/+XeTWYRUc+ZruwXtuhxkYze
Sf7dNXGiFSeUHM9h4ya7b6NnJSFd5t0dCy5oGzuCr+yDZ4XUmFF0sbmZgIn/f3gZ
XHlKYC6SQK5MNyosycdiyA5d9zZbyuAlJQG03RoHnHcAP9Dc1ew91Pq7P8yF1m9/
qS3fuQL39ZeatTXaw2ewh0qpKJ4jjv9cJ2vhsE/zB+4ALtRZh8tSQZXq9EfX7mRB
VXyNWQKV3WKdwrnuWih0hKWbt5DHDAff9Yk2dDLWKMGwsAvgnEzDHNb842m1R0aB
L6KCq9NjRHDEjf8tM7qtj3u1cIiuPhnPQCjY/MiQu12ZIvVS5ljFH4gxQ+6IHdfG
jjxDah2nGN59PRbxYvnKkKj9
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIICOjCCAcGgAwIBAgIQQvLM2htpN0RfFf51KBC49DAKBggqhkjOPQQDAzBfMQsw
CQYDVQQGEwJHQjEYMBYGA1UEChMPU2VjdGlnbyBMaW1pdGVkMTYwNAYDVQQDEy1T
ZWN0aWdvIFB1YmxpYyBTZXJ2ZXIgQXV0aGVudGljYXRpb24gUm9vdCBFNDYwHhcN
MjEwMzIyMDAwMDAwWhcNNDYwMzIxMjM1OTU5WjBfMQswCQYDVQQGEwJHQjEYMBYG
A1UEChMPU2VjdGlnbyBMaW1pdGVkMTYwNAYDVQQDEy1TZWN0aWdvIFB1YmxpYyBT
ZXJ2ZXIgQXV0aGVudGljYXRpb24gUm9vdCBFNDYwdjAQBgcqhkjOPQIBBgUrgQQA
IgNiAAR2+pmpbiDt+dd34wc7qNs9Xzjoq1WmVk/WSOrsfy2qw7LFeeyZYX8QeccC
WvkEN/U0NSt3zn8gj1KjAIns1aeibVvjS5KToID1AZTc8GgHHs3u/iVStSBDHBv+
6xnOQ6OjQjBAMB0GA1UdDgQWBBTRItpMWfFLXyY4qp3W7usNw/upYTAOBgNVHQ8B
Af8EBAMCAYYwDwYDVR0TAQH/BAUwAwEB/zAKBggqhkjOPQQDAwNnADBkAjAn7qRa
qCG76UeXlImldCBteU/IvZNeWBj7LRoAasm4PdCkT0RHlAFWovgzJQxC36oCMB3q
4S6ILuH5px0CMk7yn2xVdOOurvulGu7t0vzCAxHrRVxgED1cf5kDW21USAGKcw==
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIIFijCCA3KgAwIBAgIQdY39i658BwD6qSWn4cetFDANBgkqhkiG9w0BAQwFADBf
MQswCQYDVQQGEwJHQjEYMBYGA1UEChMPU2VjdGlnbyBMaW1pdGVkMTYwNAYDVQQD
Ey1TZWN0aWdvIFB1YmxpYyBTZXJ2ZXIgQXV0aGVudGljYXRpb24gUm9vdCBSNDYw
HhcNMjEwMzIyMDAwMDAwWhcNNDYwMzIxMjM1OTU5WjBfMQswCQYDVQQGEwJHQjEY
MBYGA1UEChMPU2VjdGlnbyBMaW1pdGVkMTYwNAYDVQQDEy1TZWN0aWdvIFB1Ymxp
YyBTZXJ2ZXIgQXV0aGVudGljYXRpb24gUm9vdCBSNDYwggIiMA0GCSqGSIb3DQEB
AQUAA4ICDwAwggIKAoICAQCTvtU2UnXYASOgHEdCSe5jtrch/cSV1UgrJnwUUxDa
ef0rty2k1Cz66jLdScK5vQ9IPXtamFSvnl0xdE8H/FAh3aTPaE8bEmNtJZlMKpnz
SDBh+oF8HqcIStw+KxwfGExxqjWMrfhu6DtK2eWUAtaJhBOqbchPM8xQljeSM9xf
iOefVNlI8JhD1mb9nxc4Q8UBUQvX4yMPFF1bFOdLvt30yNoDN9HWOaEhUTCDsG3X
ME6WW5HwcCSrv0WBZEMNvSE6Lzzpng3LILVCJ8zab5vuZDCQOc2TZYEhMbUjUDM3
IuM47fgxMMxF/mL50V0yeUKH32rMVhlATc6qu/m1dkmU8Sf4kaWD5QazYw6A3OAS
VYCmO2a0OYctyPDQ0RTp5A1NDvZdV3LFOxxHVp3i1fuBYYzMTYCQNFu31xR13NgE
SJ/AwSiItOkcyqex8Va3e0lMWeUgFaiEAin6OJRpmkkGj80feRQXEgyDet4fsZfu
+Zd4KKTIRJLpfSYFplhym3kT2BFfrsU4YjRosoYwjviQYZ4ybPUHNs2iTG7sijbt
8uaZFURww3y8nDnAtOFr94MlI1fZEoDlSfB1D++N6xybVCi0ITz8fAr/73trdf+L
HaAZBav6+CuBQug4urv7qv094PPK306Xlynt8xhW6aWWrL3DkJiy4Pmi1KZHQ3xt
zwIDAQABo0IwQDAdBgNVHQ4EFgQUVnNYZJX5khqwEioEYnmhQBWIIUkwDgYDVR0P
AQH/BAQDAgGGMA8GA1UdEwEB/wQFMAMBAf8wDQYJKoZIhvcNAQEMBQADggIBAC9c
mTz8Bl6MlC5w6tIyMY208FHVvArzZJ8HXtXBc2hkeqK5Duj5XYUtqDdFqij0lgVQ
YKlJfp/imTYpE0RHap1VIDzYm/EDMrraQKFz6oOht0SmDpkBm+S8f74TlH7Kph52
gDY9hAaLMyZlbcp+nv4fjFg4exqDsQ+8FxG75gbMY/qB8oFM2gsQa6H61SilzwZA
Fv97fRheORKkU55+MkIQpiGRqRxOF3yEvJ+M0ejf5lG5Nkc/kLnHvALcWxxPDkjB
JYOcCj+esQMzEhonrPcibCTRAUH4WAP+JWgiH5paPHxsnnVI84HxZmduTILA7rpX
DhjvLpr3Etiga+kFpaHpaPi8TD8SHkXoUsCjvxInebnMMTzD9joiFgOgyY9mpFui
TdaBJQbpdqQACj7LzTWb4OE4y2BThihCQRxEV+ioratF4yUQvNs+ZUH7G6aXD+u5
dHn5HrwdVw1Hr8Mvn4dGp+smWg9WY7ViYG4A++MnESLn/pmPNPW56MORcr3Ywx65
LvKRRFHQV80MNNVIIb/bE/FmJUNS0nAiNs2fxBx1IK1jcmMGDw4nztJqDby1ORrp
0XZ60Vzk50lJLVU3aPAaOpg+VBeHVOmmJ1CJeyAvP/+/oYtKR5j/K3tJPsMpRmAY
QqszKbrAKbkTidOIijlBO8n9pu0f9GBj39ItVQGL
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIIFazCCA1OgAwIBAgIRAIIQz7DSQONZRGPgu2OCiwAwDQYJKoZIhvcNAQELBQAw
TzELMAkGA1UEBhMCVVMxKTAnBgNVBAoTIEludGVybmV0IFNlY3VyaXR5IFJlc2Vh
cmNoIEdyb3VwMRUwEwYDVQQDEwxJU1JHIFJvb3QgWDEwHhcNMTUwNjA0MTEwNDM4
WhcNMzUwNjA0MTEwNDM4WjBPMQswCQYDVQQGEwJVUzEpMCcGA1UEChMgSW50ZXJu
ZXQgU2VjdXJpdHkgUmVzZWFyY2ggR3JvdXAxFTATBgNVBAMTDElTUkcgUm9vdCBY
MTCCAiIwDQYJKoZIhvcNAQEBBQADggIPADCCAgoCggIBAK3oJHP0FDfzm54rVygc
h77ct984kIxuPOZXoHj3dcKi/vVqbvYATyjb3miGbESTtrFj/RQSa78f0uoxmyF+
0TM8ukj13Xnfs7j/EvEhmkvBioZxaUpmZmyPfjxwv60pIgbz5MDmgK7iS4+3mX6U
A5/TR5d8mUgjU+g4rk8Kb4Mu0UlXjIB0ttov0DiNewNwIRt18jA8+o+u3dpjq+sW
T8KOEUt+zwvo/7V3LvSye0rgTBIlDHCNAymg4VMk7BPZ7hm/ELNKjD+Jo2FR3qyH
B5T0Y3HsLuJvW5iB4YlcNHlsdu87kGJ55tukmi8mxdAQ4Q7e2RCOFvu396j3x+UC
B5iPNgiV5+I3lg02dZ77DnKxHZu8A/lJBdiB3QW0KtZB6awBdpUKD9jf1b0SHzUv
KBds0pjBqAlkd25HN7rOrFleaJ1/ctaJxQZBKT5ZPt0m9STJEadao0xAH0ahmbWn
OlFuhjuefXKnEgV4We0+UXgVCwOPjdAvBbI+e0ocS3MFEvzG6uBQE3xDk3SzynTn
jh8BCNAw1FtxNrQHusEwMFxIt4I7mKZ9YIqioymCzLq9gwQbooMDQaHWBfEbwrbw
qHyGO0aoSCqI3Haadr8faqU9GY/rOPNk3sgrDQoo//fb4hVC1CLQJ13hef4Y53CI
rU7m2Ys6xt0nUW7/vGT1M0NPAgMBAAGjQjBAMA4GA1UdDwEB/wQEAwIBBjAPBgNV
HRMBAf8EBTADAQH/MB0GA1UdDgQWBBR5tFnme7bl5AFzgAiIyBpY9umbbjANBgkq
hkiG9w0BAQsFAAOCAgEAVR9YqbyyqFDQDLHYGmkgJykIrGF1XIpu+ILlaS/V9lZL
ubhzEFnTIZd+50xx+7LSYK05qAvqFyFWhfFQDlnrzuBZ6brJFe+GnY+EgPbk6ZGQ
3BebYhtF8GaV0nxvwuo77x/Py9auJ/GpsMiu/X1+mvoiBOv/2X/qkSsisRcOj/KK
NFtY2PwByVS5uCbMiogziUwthDyC3+6WVwW6LLv3xLfHTjuCvjHIInNzktHCgKQ5
ORAzI4JMPJ+GslWYHb4phowim57iaztXOoJwTdwJx4nLCgdNbOhdjsnvzqvHu7Ur
TkXWStAmzOVyyghqpZXjFaH3pO3JLF+l+/+sKAIuvtd7u+Nxe5AW0wdeRlN8NwdC
jNPElpzVmbUq4JUagEiuTDkHzsxHpFKVK7q4+63SM1N95R1NbdWhscdCb+ZAJzVc
oyi3B43njTOQ5yOf+1CceWxG1bQVs5ZufpsMljq4Ui0/1lvh+wjChP4kqKOJ2qxq
4RgqsahDYVvTH9w7jXbyLeiNdd8XM2w9U/t7y0Ff/9yi0GE44Za4rF2LN9d11TPA
mRGunUHBcnWEvgJBQl9nJEiU0Zsnvgc/ubhPgXRR4Xq37Z0j4r7g1SgEEzwxA57d
emyPxgcYxn/eR44/KJ4EBs+lVDR3veyJm+kXQ99b21/+jh5Xos1AnX5iItreGCc=
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIICGzCCAaGgAwIBAgIQQdKd0XLq7qeAwSxs6S+HUjAKBggqhkjOPQQDAzBPMQsw
CQYDVQQGEwJVUzEpMCcGA1UEChMgSW50ZXJuZXQgU2VjdXJpdHkgUmVzZWFyY2gg
R3JvdXAxFTATBgNVBAMTDElTUkcgUm9vdCBYMjAeFw0yMDA5MDQwMDAwMDBaFw00
MDA5MTcxNjAwMDBaME8xCzAJBgNVBAYTAlVTMSkwJwYDVQQKEyBJbnRlcm5ldCBT
ZWN1cml0eSBSZXNlYXJjaCBHcm91cDEVMBMGA1UEAxMMSVNSRyBSb290IFgyMHYw
EAYHKoZIzj0CAQYFK4EEACIDYgAEzZvVn4CDCuwJSvMWSj5cz3es3mcFDR0HttwW
+1qLFNvicWDEukWVEYmO6gbf9yoWHKS5xcUy4APgHoIYOIvXRdgKam7mAHf7AlF9
ItgKbppbd9/w+kHsOdx1ymgHDB/qo0IwQDAOBgNVHQ8BAf8EBAMCAQYwDwYDVR0T
AQH/BAUwAwEB/zAdBgNVHQ4EFgQUfEKWrt5LSDv6kviejM9ti6lyN5UwCgYIKoZI
zj0EAwMDaAAwZQIwe3lORlCEwkSHRhtFcP9Ymd70/aTSVaYgLXTWNLxBo1BfASdW
tL4ndQavEi51mI38AjEAi/V3bNTIZargCyzuFJ0nN6T5U6VR5CmD1/iQMVtCnwr1
/q4AaOeMSQ+2b1tbFfLn
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIIDjjCCAnagAwIBAgIQAzrx5qcRqaC7KGSxHQn65TANBgkqhkiG9w0BAQsFADBh
MQswCQYDVQQGEwJVUzEVMBMGA1UEChMMRGlnaUNlcnQgSW5jMRkwFwYDVQQLExB3
d3cuZGlnaWNlcnQuY29tMSAwHgYDVQQDExdEaWdpQ2VydCBHbG9iYWwgUm9vdCBH
MjAeFw0xMzA4MDExMjAwMDBaFw0zODAxMTUxMjAwMDBaMGExCzAJBgNVBAYTAlVT
MRUwEwYDVQQKEwxEaWdpQ2VydCBJbmMxGTAXBgNVBAsTEHd3dy5kaWdpY2VydC5j
b20xIDAeBgNVBAMTF0RpZ2lDZXJ0IEdsb2JhbCBSb290IEcyMIIBIjANBgkqhkiG
9w0BAQEFAAOCAQ8AMIIBCgKCAQEAuzfNNNx7a8myaJCtSnX/RrohCgiN9RlUyfuI
2/Ou8jqJkTx65qsGGmvPrC3oXgkkRLpimn7Wo6h+4FR1IAWsULecYxpsMNzaHxmx
1x7e/dfgy5SDN67sH0NO3Xss0r0upS/kqbitOtSZpLYl6ZtrAGCSYP9PIUkY92eQ
q2EGnI/yuum06ZIya7XzV+hdG82MHauVBJVJ8zUtluNJbd134/tJS7SsVQepj5Wz
tCO7TG1F8PapspUwtP1MVYwnSlcUfIKdzXOS0xZKBgyMUNGPHgm+F6HmIcr9g+UQ
vIOlCsRnKPZzFBQ9RnbDhxSJITRNrw9FDKZJobq7nMWxM4MphQIDAQABo0IwQDAP
BgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIBhjAdBgNVHQ4EFgQUTiJUIBiV
5uNu5g/6+rkS7QYXjzkwDQYJKoZIhvcNAQELBQADggEBAGBnKJRvDkhj6zHd6mcY
1Yl9PMWLSn/pvtsrF9+wX3N3KjITOYFnQoQj8kVnNeyIv/iPsGEMNKSuIEyExtv4
NeF22d+mQrvHRAiGfzZ0JFrabA0UWTW98kndth/Jsw1HKj2ZL7tcu7XUIOGZX1NG
Fdtom/DzMNU+MeKNhJ7jitralj41E6Vf8PlwUHBHQRFXGU7Aj64GxJUTFy8bJZ91
8rGOmaFvE7FBcf6IKshPECBV1/MUReXgRPTqh5Uykw7+U0b6LJ3/iyK5S9kJRaTe
pLiaWN0bfVKfjllDiIGknibVb63dDcY3fe0Dkhvld1927jyNxF1WW6LZZm6zNTfl
MrY=
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIICPzCCAcWgAwIBAgIQBVVWvPJepDU1w6QP1atFcjAKBggqhkjOPQQDAzBhMQsw
CQYDVQQGEwJVUzEVMBMGA1UEChMMRGlnaUNlcnQgSW5jMRkwFwYDVQQLExB3d3cu
ZGlnaWNlcnQuY29tMSAwHgYDVQQDExdEaWdpQ2VydCBHbG9iYWwgUm9vdCBHMzAe
Fw0xMzA4MDExMjAwMDBaFw0zODAxMTUxMjAwMDBaMGExCzAJBgNVBAYTAlVTMRUw
EwYDVQQKEwxEaWdpQ2VydCBJbmMxGTAXBgNVBAsTEHd3dy5kaWdpY2VydC5jb20x
IDAeBgNVBAMTF0RpZ2lDZXJ0IEdsb2JhbCBSb290IEczMHYwEAYHKoZIzj0CAQYF
K4EEACIDYgAE3afZu4q4C/sLfyHS8L6+c/MzXRq8NOrexpu80JX28MzQC7phW1FG
fp4tn+6OYwwX7Adw9c+ELkCDnOg/QW07rdOkFFk2eJ0DQ+4QE2xy3q6Ip6FrtUPO
Z9wj/wMco+I+o0IwQDAPBgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIBhjAd
BgNVHQ4EFgQUs9tIpPmhxdiuNkHMEWNpYim8S8YwCgYIKoZIzj0EAwMDaAAwZQIx
AK288mw/EkrRLTnDCgmXc/SINoyIJ7vmiI1Qhadj+Z4y3maTD/HMsQmP3Wyr+mt/
oAIwOWZbwmSNuJ5Q3KjVSaLtx9zRSX8XAbjIho9OjIgrqJqpisXRAL34VOKa5Vt8
sycX
-----END CERTIFICATE-----
"""


# ---------------------------------------------------------------- core (no MO2 needed, testable on its own)

def vtuple(v):
    out = []
    for part in str(v or "0").replace("-", ".").split("."):
        num = "".join(ch for ch in part if ch.isdigit())
        out.append(int(num) if num else 0)
    while len(out) > 1 and out[-1] == 0:
        out.pop()
    return tuple(out)


_RELEASE_URL = re.compile(r"^https://github\.com/([^/]+/[^/]+)/releases/(?:download/([^/]+)|latest/download)/([^/?#]+)$")
_token = []
_tester = [False]  # set from the plugin setting "test_builds"


def github_token():
    """Token for PRIVATE test builds: GH_TOKEN / GITHUB_TOKEN, else `gh auth token`. Only looked up when the player
    switched "test_builds" on; everybody else downloads anonymously and their GitHub sign-in is never read."""
    if not _tester[0]:
        return ""
    if not _token:
        tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
        if not tok:
            for gh in ("gh", r"C:\Program Files\GitHub CLI\gh.exe"):
                try:
                    tok = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, timeout=10,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
                except Exception:
                    tok = ""
                if tok:
                    break
        _token.append(tok)
    return _token[0]


def _windows_fetch_roots():
    """Windows downloads a missing root certificate only when one of its own programs meets it. Python never triggers
    that, so let the curl that comes with Windows open GitHub's addresses once. The result is not used."""
    curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    if os.name != "nt" or not curl.is_file():
        return
    procs = [subprocess.Popen([str(curl), "-s", "-o", "NUL", "--max-time", "10", "https://%s/" % host],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=0x08000000)  # no console window
             for host in GITHUB_HOSTS]
    for p in procs:
        try:
            p.wait(12)
        except subprocess.TimeoutExpired:
            p.kill()


def _ssl_context():
    """The certificates Windows trusts, plus the public roots GitHub uses: some PCs miss one of them."""
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cadata=GITHUB_ROOTS)
    return ctx


def _urlopen(req, timeout):
    """urlopen that also works on a PC with missing root certificates. The check itself is never switched off."""
    for last in (False, True):
        try:
            return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())
        except urllib.error.URLError as e:
            if not isinstance(e.reason, ssl.SSLCertVerificationError):
                raise
            if last:
                raise ConnectionError(CERT_HELP % e.reason) from e
        _windows_fetch_roots()


def open_url(url, timeout=60):
    """urlopen; a github release asset url goes through the API with the token when one exists (private repo)."""
    m = _RELEASE_URL.match(url)
    tok = github_token() if m and m.group(1).lower() == STAGING_REPO else ""
    if not tok:
        return _urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)
    repo, tag, name = m.groups()
    api = "https://api.github.com/repos/%s/releases/%s" % (repo, ("tags/" + tag) if tag else "latest")
    hdr = {"User-Agent": UA, "Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"}
    with _urlopen(urllib.request.Request(api, headers=hdr), timeout=timeout) as r:
        rel = json.loads(r.read().decode("utf-8"))
    asset = next((x for x in rel.get("assets", []) if x["name"] == name), None)
    if asset is None:
        raise FileNotFoundError("%s not in release %s" % (name, rel.get("tag_name")))
    hdr["Accept"] = "application/octet-stream"
    return _urlopen(urllib.request.Request(asset["url"], headers=hdr), timeout=timeout)


def staging_asset_url(name, prefix, timeout=20):
    """Test builds live in the PRIVATE repo STAGING_REPO, so only accounts with access (testers) can see them.
    -> download url of <name> in the newest staging release whose tag starts with <prefix>, or None
    (no GitHub sign-in, no access, nothing there)."""
    tok = github_token()
    if not tok:
        return None
    api = "https://api.github.com/repos/%s/releases?per_page=30" % STAGING_REPO
    hdr = {"User-Agent": UA, "Accept": "application/vnd.github+json", "Authorization": "Bearer " + tok}
    try:
        with _urlopen(urllib.request.Request(api, headers=hdr), timeout=timeout) as r:
            rels = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None
    for rel in rels:  # newest first
        if (not rel.get("draft") and rel.get("tag_name", "").startswith(prefix)
                and any(a["name"] == name for a in rel.get("assets", []))):
            return "https://github.com/%s/releases/download/%s/%s" % (STAGING_REPO, rel["tag_name"], name)
    return None


def merge_manifests(public, staging):
    """Addon list for testers: per addon id the higher version wins; staging entries are marked "test"."""
    if not staging:
        return public
    if not public:
        public = {"schema": 1, "addons": []}
    out = dict(public)
    by_id = {a["id"]: a for a in public.get("addons", [])}
    for a in staging.get("addons", []):
        cur = by_id.get(a["id"])
        if cur is None or vtuple(a.get("version")) > vtuple(cur.get("version")):
            by_id[a["id"]] = dict(a, test=True)
    out["addons"] = list(by_id.values())
    return out


def fetch_manifest(url, timeout=20, fresh=False):
    data = None
    if fresh and url == DEFAULT_MANIFEST:
        try:
            req = urllib.request.Request(FRESH_MANIFEST, headers={"User-Agent": UA,
                                                                  "Accept": "application/vnd.github.raw+json"})
            with _urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception:
            data = None  # e.g. too many requests: the normal address still works
    if data is None:
        with open_url(url, timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    if data.get("schema") != 1:
        raise ValueError("unknown manifest schema %r" % data.get("schema"))
    return data


def read_meta_version(mod_dir):
    meta = mod_dir / "meta.ini"
    if not meta.is_file():
        return None
    for line in meta.read_text("utf-8", errors="replace").splitlines():
        if line.strip().lower().startswith("version="):
            return line.split("=", 1)[1].strip() or None
    return None


def _bundles(mod_dir, rule):
    """True for a bigger mod that only brings the addon's files along (more files than the rule's "max_files")."""
    most = rule.get("max_files")
    if not most:
        return False
    files = (f for f in Path(mod_dir).rglob("*") if f.is_file())
    return next(itertools.islice(files, int(most), None), None) is not None


def scan_mods(mods_dir, manifest, active=None):
    """-> {addon id: {"mod": folder name, "version": str, "active": bool, "copies": [folder names]}} for every installed
    LEWD mod we can identify. "copies" = all folders with that id in the same state, "mod" included.
    active = set of enabled mod names. Enabled mods always win. A DISABLED mod only counts when no enabled mod has
    that id, and then only when it carries lewd_addon.json (a fresh install MO2 left unticked) - a disabled mod that
    merely matches a detect file is an old copy and is ignored (2026-10-13: old 'LEWD VHS-2' taken as the base).
    Several folders with the same id: the highest version wins."""
    found, sleeping = {}, {}
    detect = [(a["id"], a["detect"], a.get("version")) for a in manifest.get("addons", []) if a.get("detect")]
    for d in sorted(Path(mods_dir).iterdir()) if Path(mods_dir).is_dir() else []:
        if not d.is_dir() or d.name.endswith("_separator"):
            continue
        on = active is None or d.name in active
        hits = []
        idf = d / ID_FILE
        if idf.is_file():
            try:
                info = json.loads(idf.read_text("utf-8"))
                hits.append((info["id"], str(info.get("version", "0"))))
            except Exception:
                pass
        if on:
            for aid, rule, newest in detect:
                f = rule.get("file")
                if f and (d / f).is_file() and aid not in [h[0] for h in hits] and not _bundles(d, rule):
                    if rule.get("sha256"):  # installed by hand: the same file as in the newest version, or an older one
                        digest = file_sha256(d / f)
                        ver = newest if digest == rule["sha256"].lower() else rule.get("known", {}).get(digest, "0")
                    else:
                        ver = read_meta_version(d) or "0"
                    hits.append((aid, ver))
        target = found if on else sleeping
        for aid, ver in hits:
            cur = target.get(aid)
            copies = (cur["copies"] if cur else []) + [d.name]
            if cur is None or vtuple(ver) > vtuple(cur["version"]):
                cur = target[aid] = {"mod": d.name, "version": ver, "active": on}
            cur["copies"] = copies
    for aid, v in sleeping.items():
        found.setdefault(aid, v)
    return found


def wanted_markers(mods_dir):
    """-> {addon id: [mod folder names that asked for it]} from the FOMOD marker files."""
    out = {}
    root = Path(mods_dir)
    if not root.is_dir():
        return out
    for d in root.iterdir():
        w = d.joinpath(*WANT_DIR)
        if w.is_dir():
            for f in w.iterdir():
                if f.is_file():
                    out.setdefault(f.name, []).append(d.name)
    return out


def _need(why, name, minv):
    v = "" if vtuple(minv) == (0,) else " %s or newer" % minv
    return ("%s needs %s%s." % (why, name, v)) if why else ("%s%s:" % (name, v))


def resolve(picked, manifest, installed):
    """Order the picked addon ids + every missing/outdated requirement, requirements first.
    -> (install list of addon dicts, problems list of str)"""
    by_id = {a["id"]: a for a in manifest.get("addons", [])}
    order, problems, ok = [], [], {}

    def need(aid, minv, why):
        have = installed.get(aid)
        if have and vtuple(have["version"]) >= vtuple(minv):
            return True
        return visit(aid, why, minv)

    def visit(aid, why, minv="0"):
        """True when aid will be there (queued); an addon whose requirement fails is skipped with a problem line."""
        if aid in ok:
            return ok[aid]
        ok[aid] = False
        a = by_id.get(aid)
        if a is None:
            problems.append(_need(why, "'%s'" % aid, minv) + " It is not in the addon list.")
            return False
        name = a.get("name", aid)
        if vtuple(a.get("version")) < vtuple(minv):
            problems.append(_need(why, name, minv) + " Newest available: %s." % a.get("version"))
            return False
        if not a.get("url"):
            where = (" Get it here: " + a["page"]) if a.get("page") else ""
            problems.append(_need(why, name, minv) + " It is not downloadable yet, install it by hand." + where)
            return False
        if not all([need(r["id"], r.get("min", "0"), name) for r in a.get("requires", [])]):
            problems.append("%s skipped." % name)
            return False
        order.append(a)
        ok[aid] = True
        return True

    for aid in picked:
        have, a = installed.get(aid), by_id.get(aid)
        if have and (a is None or vtuple(have["version"]) >= vtuple(a.get("version"))):
            continue  # already there and up to date
        visit(aid, None)
    return order, problems


def download(url, dest, sha256=None, progress=None, cancel=None):
    """Download to dest (.part first), verify sha256. progress(done, total) is called from this thread."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256 and file_sha256(dest) == sha256.lower():
        return dest
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    with open_url(url) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancel and cancel.is_set():
                raise InterruptedError("cancelled")
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if sha256 and h.hexdigest() != sha256.lower():
        part.unlink(missing_ok=True)
        raise ValueError("checksum mismatch for %s" % dest.name)
    os.replace(part, dest)
    return dest


def fetch_banner(manifest, folder):
    """The picture for the top of the window (manifest "banner") -> its path, or None: it is only decoration."""
    try:
        b = manifest["banner"]
        dest = Path(folder) / ("banner-%s.jpg" % b["sha256"][:12])
        return dest if dest.is_file() else download(b["url"], dest, b["sha256"])
    except Exception:
        return None


_counts = [0.0, {}]  # when they were read, {addon id: downloads}


def github_downloads(fresh=False, max_age=600):
    """{addon id: downloads over all its versions}; files are named <id>-<version>.zip. Never an error: only decoration."""
    if fresh or time.time() - _counts[0] > max_age:
        _counts[0] = time.time()  # also after a failure: don't ask again right away
        try:
            req = urllib.request.Request(RELEASES, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
            with _urlopen(req, timeout=5) as r:
                rels = json.loads(r.read().decode("utf-8"))
            counts = {}
            for x in (a for rel in rels for a in rel.get("assets", [])):
                if x["name"].endswith(".zip") and "-" in x["name"]:
                    aid = x["name"].rsplit("-", 1)[0]
                    counts[aid] = counts.get(aid, 0) + int(x["download_count"])
            _counts[1] = counts
        except Exception:
            pass
    return _counts[1]


def links_html(manifest):
    """The manifest's "links" (Discord threads and so on) as one line of HTML; "" if there are none."""
    try:
        return " &nbsp;|&nbsp; ".join('<a href="%s">%s</a>' % (html.escape(x["url"]), html.escape(x["name"]))
                                      for x in manifest.get("links", []) if x["url"].startswith("https://"))
    except Exception:  # like the banner, never a reason not to open the window
        return ""


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def zip_has_fomod(path):
    with zipfile.ZipFile(path) as z:
        return any(n.lower().replace("\\", "/").endswith("fomod/moduleconfig.xml") for n in z.namelist())


HD_DIR = "hd icons/"


def write_id(mod_dir, addon):
    (Path(mod_dir) / ID_FILE).write_text(json.dumps({"id": addon["id"], "version": addon["version"]}, indent=1), "utf-8")


def replaced_mods(done, installed):
    """Ticked mods that a just installed addon takes the place of -> {old folder: new folder}: all older copies of it
    under other names, and the mods named in its "replaces". A folder that also holds other addons is left alone."""
    def folders(v):
        return v.get("copies") or [v["mod"]]

    out = {}
    for a, new in done:
        ids = {a["id"], *a.get("replaces", [])}
        for i in ids:
            old = installed.get(i)
            if not old or not old.get("active"):
                continue
            for folder in folders(old):
                if folder != new and all(k in ids for k, v in installed.items() if folder in folders(v)):
                    out[folder] = new
    return out


def extract_mod(zip_path, mods_dir, addon, hd=True):
    """Plain addon zip (gamedata/... + lewd_addon.json) -> <mods>/<mod_name>, replacing an older copy.
    An optional "HD icons/gamedata/..." folder in the zip (LEWD ASS modules) is merged over gamedata when hd is on
    and skipped otherwise.
    A copy the player installed by hand is kept under another name instead of being replaced."""
    target = Path(mods_dir) / addon["mod_name"]
    tmp = target.with_name(target.name + ".lewdtmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    with zipfile.ZipFile(zip_path) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        for i in infos:
            p = Path(i.filename)
            if p.is_absolute() or ".." in p.parts:
                raise ValueError("unsafe path in zip: %s" % i.filename)
        hd_files = [i for i in infos if i.filename.replace("\\", "/").lower().startswith(HD_DIR)]
        for i in infos:
            if i not in hd_files:
                z.extract(i, tmp)
        if hd:
            for i in hd_files:
                rel = i.filename.replace("\\", "/")[len(HD_DIR):]
                dest = tmp / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
    write_id(tmp, addon)
    (tmp / "meta.ini").write_text(
        "[General]\ngameName=stalkeranomaly\nmodid=0\nversion=%s\ninstallationFile=%s\nurl=%s\n"
        "comments=installed by LEWD Addon Manager\n" % (addon["version"], Path(zip_path).name, addon.get("url", "")),
        "utf-8")
    if target.exists():
        if (target / ID_FILE).is_file():
            shutil.rmtree(target)
        else:
            old, n = target.with_name(target.name + " (old copy)"), 2
            while old.exists():
                old, n = target.with_name("%s (old copy %d)" % (target.name, n)), n + 1
            os.replace(target, old)
    os.replace(tmp, target)
    return target


# ---------------------------------------------------------------- LEWD Modded Exes (core, no MO2 needed)

def exes_installed(game_dir):
    """Version in <game>/bin_lewd/lewd-exes.json, or "" when not installed."""
    try:
        return json.loads((Path(game_dir) / EXES_BIN / "lewd-exes.json").read_text("utf-8")).get("version", "")
    except (OSError, ValueError):
        return ""


def fetch_exes_manifest(url, timeout=20):
    with open_url(url, timeout) as r:
        m = json.loads(r.read().decode("utf-8"))
    if not m.get("version") or not m.get("zip") or not m.get("files"):
        raise ValueError("lewd-exes.json is incomplete")
    return m


def exes_zip_url(manifest_url, manifest):
    """The release zip next to the manifest, pinned to the manifest's release tag (public tag = version)."""
    m = _RELEASE_URL.match(manifest_url)
    if m:
        return "https://github.com/%s/releases/download/%s/%s" % (m.group(1), m.group(2) or manifest["version"],
                                                                 manifest["zip"])
    return manifest_url.rsplit("/", 1)[0] + "/" + manifest["zip"]


def exes_extract(zip_path, manifest, out_dir):
    """Unpack the release zip and check every file listed in the manifest (SHA-256)."""
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    with zipfile.ZipFile(zip_path) as z:
        for n in z.namelist():
            p = Path(n)
            if p.is_absolute() or ".." in p.parts:
                raise ValueError("unsafe path in zip: %s" % n)
        z.extractall(out_dir)
    for rel, digest in manifest["files"].items():
        f = out_dir.joinpath(*rel.split("/"))
        if not f.is_file():
            raise ValueError("missing from the zip: %s" % rel)
        if file_sha256(f) != digest.lower():
            raise ValueError("checksum mismatch: %s" % rel)
    return out_dir


def exes_install(game_dir, mods_dir, pkg, manifest):
    """bin_lewd.new = runtime files of bin/ (DLLs, ini) + our exes + manifest; swap it in (old -> bin_lewd.prev);
    db/ -> the "Modded Exes - LEWD" mod. bin/ itself is never written to."""
    game = Path(game_dir)
    cur, new, prev = game / EXES_BIN, game / (EXES_BIN + ".new"), game / (EXES_BIN + ".prev")
    if new.exists():
        shutil.rmtree(new)
    new.mkdir(parents=True)
    src_bin = game / "bin"
    if src_bin.is_dir():
        for f in src_bin.iterdir():
            if f.is_file() and f.suffix.lower() not in (".exe", ".pdb", ".log"):
                shutil.copy2(f, new / f.name)
    for f in (Path(pkg) / "bin").iterdir():
        shutil.copy2(f, new / f.name)
    (new / "lewd-exes.json").write_text(json.dumps(manifest, indent=1), "utf-8")
    if (Path(pkg) / "db").is_dir():
        shutil.copytree(Path(pkg) / "db", new / EXES_DB)
    if (Path(pkg) / "License.txt").is_file():
        shutil.copy2(Path(pkg) / "License.txt", new / "License.txt")
    if cur.exists():
        old_prev = game / (EXES_BIN + ".prev.old")
        if old_prev.exists():
            shutil.rmtree(old_prev)
        if prev.exists():
            os.replace(prev, old_prev)
        try:
            os.replace(cur, prev)
        except OSError:
            if old_prev.exists():
                os.replace(old_prev, prev)
            shutil.rmtree(new, ignore_errors=True)
            raise RuntimeError("bin_lewd is in use. Close the game and try again.")
        shutil.rmtree(old_prev, ignore_errors=True)
    os.replace(new, cur)
    exes_sync_mod(game, mods_dir)
    return manifest["version"]


def exes_sync_mod(game_dir, mods_dir):
    """Write the gamedata of the build in bin_lewd into the "Modded Exes - LEWD" mod. An exe with another build's
    gamedata crashes on load (scripts call engine functions it does not have), so the two always move together."""
    cur, mod = Path(game_dir) / EXES_BIN, Path(mods_dir) / EXES_MOD
    version = exes_installed(game_dir)
    mod.mkdir(parents=True, exist_ok=True)
    if (mod / "db").exists():
        shutil.rmtree(mod / "db")
    if (cur / EXES_DB).is_dir():
        shutil.copytree(cur / EXES_DB, mod / "db")
    (mod / "meta.ini").write_text(
        "[General]\ngameName=stalkeranomaly\nmodid=0\nversion=%s\n"
        "comments=installed by LEWD Addon Manager (LEWD Modded Exes gamedata)\n" % version, "utf-8")


def exes_rollback(game_dir, mods_dir):
    """Swap bin_lewd and bin_lewd.prev. -> the version now active."""
    game = Path(game_dir)
    cur, prev, tmp = game / EXES_BIN, game / (EXES_BIN + ".prev"), game / (EXES_BIN + ".swap")
    if not prev.is_dir():
        raise RuntimeError("There is no previous build to roll back to.")
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        if cur.exists():
            os.replace(cur, tmp)
        os.replace(prev, cur)
        if tmp.exists():
            os.replace(tmp, prev)
    except OSError:
        if not cur.exists() and tmp.exists():
            os.replace(tmp, cur)
        raise RuntimeError("bin_lewd is in use. Close the game and try again.")
    exes_sync_mod(game_dir, mods_dir)
    return exes_installed(game_dir)


def exes_redirect(game_dir, path):
    """bin/X.exe -> bin_lewd/X.exe when that exists, else None."""
    try:
        p = Path(path).resolve()
        if p.suffix.lower() != ".exe" or p.parent != (Path(game_dir) / "bin").resolve():
            return None
        cand = Path(game_dir) / EXES_BIN / p.name
        return cand if cand.is_file() else None
    except (OSError, ValueError, TypeError):
        return None


def other_version(addon, have):
    """True for a copy installed by hand that is not the newest version: older, or changed by the player."""
    return bool(have) and vtuple(have["version"]) == (0,) and bool((addon.get("detect") or {}).get("sha256"))


def is_new(addon, have, today=None):
    """Just added to the list ("added": "YYYY-MM-DD") and the player does not have it yet."""
    try:
        added = datetime.date.fromisoformat(addon.get("added") or "")
    except (TypeError, ValueError):
        return False
    return not have and ((today or datetime.date.today()) - added).days < NEW_DAYS


def page_updates(manifest, installed):
    """Installed LEWD mods with a newer version that is published on a web page (no direct download)."""
    out = []
    for a in manifest.get("addons", []):
        have = installed.get(a["id"])
        if (have and have.get("active") and not a.get("url") and str(a.get("page", "")).startswith("https://")
                and vtuple(have["version"]) != (0,) and vtuple(a.get("version")) > vtuple(have["version"])):
            out.append(a)
    return out


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%.0f %s" if unit in ("B", "KB") else "%.1f %s") % (n, unit)
        n /= 1024.0


# ---------------------------------------------------------------- MO2 side

HELP_HTML = """
<h3>LEWD Addon Manager</h3>
<p>Installs and updates LEWD mods and their optional extras. Tick what you want: it downloads from GitHub and installs
each one as its own mod in MO2, already ticked. Extras go right below the mod they belong to.</p>
<p><b>When does it show up?</b></p>
<ul>
<li>After you install a LEWD mod and ticked a DOWNLOAD option in its installer: it offers exactly those.</li>
<li>When MO2 starts and something you already have got a newer version (for example new scopes in the all-in
collection). Close the window and it stays quiet about that version.</li>
<li>Any time from <b>Tools &gt; LEWD Addons</b>: the full list, with what you have and what is new.
<b>Refresh</b> looks online again. A new version can take a minute to show up.</li>
</ul>
<p><b>Good to know</b></p>
<ul>
<li>Mods that were added in the last two weeks are marked NEW until you have them.</li>
<li>Requirements are added on their own (for example a camo pack needs its gun mod).</li>
<li>Every download is checked (SHA-256) before it is installed. Files land in MO2's downloads folder under
"LEWD addons", so you can reinstall without downloading again.</li>
<li>Every addon zip is a normal mod archive: you can also install it by hand from the GitHub release page.</li>
<li>Some LEWD mods are published on ModDB. For those it tells you about a new version and opens the page.</li>
<li>To remove an addon, delete its mod in MO2 like any other.</li>
<li>Settings (MO2 &gt; Settings &gt; Plugins &gt; LEWD Addon Manager): update notices, HD icons, offer installer picks.</li>
<li>If you already have a mod under another name, or a new mod replaces an older one, the old one is unticked. It is
never deleted.</li>
</ul>
<p>The plugin asks before it updates itself. It never deletes or changes mods that are not LEWD mods.</p>
"""

HELP_EXES = """
<p><b>LEWD Modded Exes</b></p>
<ul>
<li>What it is: a replacement for the game's exe. It is the Modded Exes by themrdemonized plus engine changes that some
LEWD mods use. You only need it if a mod says so.</li>
<li>It is optional. Nothing is installed until you click "LEWD Modded Exes..." and say yes.</li>
<li>Your own exes in the <code>bin</code> folder are not touched. The LEWD ones go into a new folder next to it,
<code>bin_lewd</code>.</li>
<li>Once installed, keep "Anomaly (DX11-AVX)" or "Anomaly (DX11)" selected on the right in MO2 and press Run. There is
no new entry to pick: MO2 runs the LEWD exe instead of yours. The Anomaly launcher and DirectX 8, 9 and 10 still start
your own exe.</li>
<li>To go back, click the same button and choose "Use stock exes". "Roll back" returns to the previous LEWD build.</li>
<li>It adds one mod to your list, "Modded Exes - LEWD". Leave it ticked: without it, MO2 starts your own exe. If you
use several MO2 profiles, tick it in each one where you want the LEWD exe.</li>
</ul>
"""


try:
    import mobase
    from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, QUrl
    from PyQt6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPixmap
    from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                                 QMessageBox, QProgressDialog, QTreeWidget, QTreeWidgetItem, QVBoxLayout)
except ImportError:  # running the core tests outside MO2
    mobase = None

if mobase is not None:

    def new_badge(ratio):
        """The word NEW on an orange tag. A picture, because MO2 themes override text colours."""
        pix = QPixmap(int(36 * ratio), int(16 * ratio))
        pix.setDevicePixelRatio(ratio)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(NEW_COLOR))
        p.drawRoundedRect(QRectF(0, 0, 36, 16), 4, 4)
        font = QFont()
        font.setPixelSize(11)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#171912"))
        p.drawText(QRectF(0, 0, 36, 16), Qt.AlignmentFlag.AlignCenter, "NEW")
        p.end()
        return QIcon(pix)

    class AddonDialog(QDialog):
        REFRESH = 2  # exec() result, next to Accepted and Rejected

        def __init__(self, parent, manifest, installed, preselect=(), intro=None, exes_cb=None, banner=None,
                     refresh=False):
            super().__init__(parent)
            self.setWindowTitle("LEWD Addons - version %s" % __version__)
            self.resize(820, 520)
            lay = QVBoxLayout(self)
            pix = QPixmap(str(banner)) if banner else QPixmap()
            if not pix.isNull():
                pix.setDevicePixelRatio(pix.width() / BANNER_WIDTH)
                pic = QLabel()
                pic.setPixmap(pix)
                pic.setMinimumWidth(1)  # the window can still be made narrower
                pic.setStyleSheet("background: #171912")
                lay.addWidget(pic)
                self.resize(BANNER_WIDTH + 2 * lay.contentsMargins().left(), 660)
            lab = QLabel(intro or "Tick the addons to install or update. Requirements are added automatically.")
            lab.setWordWrap(True)
            lay.addWidget(lab)
            self.news = QLabel()  # says what is new even when its row is further down the list
            self.news.setTextFormat(Qt.TextFormat.RichText)
            self.news.setWordWrap(True)
            self.news.linkActivated.connect(self._show_row)
            lay.addWidget(self.news)
            self.tree = QTreeWidget()
            self.tree.setIconSize(QSize(36, 16))
            badge, fresh = new_badge(self.devicePixelRatioF()), []
            self.tree.setHeaderLabels(["Addon", "Size", "Installed", "Available", "Downloads", "Notes"])
            self.tree.setToolTip("Hover an addon for its description. Tick it to install or update.")
            for col, width in enumerate((300, 75, 105, 80, 80)):
                self.tree.setColumnWidth(col, width)
            counts = github_downloads()
            packs = {}
            pages = {a["id"]: a["page"] for a in page_updates(manifest, installed)}
            for a in manifest.get("addons", []):
                on_page = a["id"] in pages
                if (not a.get("url") and not on_page) or a.get("hidden"):
                    continue
                pack = packs.get(a.get("pack", "Other"))
                if pack is None:
                    pack = packs[a.get("pack", "Other")] = QTreeWidgetItem(self.tree, [a.get("pack", "Other")])
                    pack.setExpanded(True)
                have = installed.get(a["id"])
                hv = have["version"] if have else ""
                state = "" if not have else ("up to date" if vtuple(hv) >= vtuple(a["version"]) else "update")
                if other_version(a, have):  # never ticked in advance: it can be the player's own edit
                    hv, state = "different version", "tick to replace your copy"
                if a.get("test"):
                    state = (state + ", " if state else "") + "TEST BUILD"
                if on_page:
                    state = "update: double-click to open its page"
                size = "" if on_page else human(a.get("size", 0))
                it = QTreeWidgetItem(pack, [a.get("name", a["id"]), size, hv, a["version"], "", state])
                here, moddb = counts.get(a["id"], 0), a.get("moddb_downloads") or 0
                if here or moddb:
                    it.setText(4, "{:,}".format(here + moddb))
                    it.setTextAlignment(4, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    it.setToolTip(4, "{:,} on ModDB, {:,} on GitHub".format(moddb, here) if moddb else
                                  "{:,} on GitHub".format(here))
                it.setToolTip(0, a.get("description", ""))
                it.setToolTip(5, a.get("description", ""))
                if is_new(a, have):
                    fresh.append(a)
                    it.setIcon(0, badge)
                    bold = it.font(0)
                    bold.setBold(True)
                    it.setFont(0, bold)
                    tint = QColor(NEW_COLOR)
                    tint.setAlpha(50)
                    for col in range(self.tree.columnCount()):
                        it.setBackground(col, tint)
                    if not state:
                        it.setText(5, "just added")
                if on_page:
                    it.setData(0, Qt.ItemDataRole.UserRole + 1, a["page"])
                    continue
                it.setData(0, Qt.ItemDataRole.UserRole, a["id"])
                tick = (a["id"] in preselect and not other_version(a, have)) or state == "update"
                it.setCheckState(0, Qt.CheckState.Checked if tick else Qt.CheckState.Unchecked)
            self.news.setText("<b style='color:%s'>NEW:</b> &nbsp;%s" % (NEW_COLOR, " &nbsp;&middot;&nbsp; ".join(
                '<a href="%s" style="color:%s">%s</a>' % (html.escape(a["id"]), NEW_COLOR,
                                                          html.escape(a.get("name", a["id"]))) for a in fresh)))
            self.news.setVisible(bool(fresh))
            self.tree.itemDoubleClicked.connect(self._open_page)
            lay.addWidget(self.tree)
            row = QHBoxLayout()
            links = links_html(manifest)
            if links:
                line = QLabel("Questions, bugs, news: &nbsp;" + links)
                line.setObjectName("links")
                line.setTextFormat(Qt.TextFormat.RichText)
                line.setWordWrap(True)
                line.setOpenExternalLinks(True)
                row.addWidget(line, 1)
            ver = QLabel("Version " + __version__)
            ver.setObjectName("version")
            ver.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ver.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)  # to copy into a bug report
            row.addWidget(ver)
            lay.addLayout(row)
            bb = QDialogButtonBox()
            help_btn = bb.addButton("What is this?", QDialogButtonBox.ButtonRole.HelpRole)
            help_btn.setToolTip("What the LEWD Addon Manager does and when it shows up")
            help_btn.clicked.connect(lambda: QMessageBox.information(self, "LEWD Addon Manager",
                                                                     HELP_HTML + (HELP_EXES if exes_cb else "")))
            if exes_cb is not None:
                exes_btn = bb.addButton("LEWD Modded Exes...", QDialogButtonBox.ButtonRole.ActionRole)
                exes_btn.setToolTip("Install or update the LEWD engine build, switch to the stock exes or roll back")
                exes_btn.clicked.connect(lambda: (self.reject(), exes_cb()))
            if refresh:
                ref_btn = bb.addButton("Refresh", QDialogButtonBox.ButtonRole.ActionRole)
                ref_btn.setToolTip("Look online again for new mods and versions")
                ref_btn.clicked.connect(lambda: self.done(self.REFRESH))
            ok_btn = bb.addButton("Install / update ticked", QDialogButtonBox.ButtonRole.AcceptRole)
            ok_btn.setToolTip("Download the ticked addons (and anything they need), check them and install each as "
                              "its own mod, below the mod it belongs to")
            bb.addButton(QDialogButtonBox.StandardButton.Close)
            bb.accepted.connect(self.accept)
            bb.rejected.connect(self.reject)
            lay.addWidget(bb)

        def _show_row(self, aid):
            for (rid, _version), it in self._rows():
                if rid == aid:
                    self.tree.setCurrentItem(it)
                    self.tree.scrollToItem(it, QAbstractItemView.ScrollHint.PositionAtCenter)

        def _open_page(self, item, _column):
            url = item.data(0, Qt.ItemDataRole.UserRole + 1)
            if url:
                QDesktopServices.openUrl(QUrl(url))

        def _rows(self):
            root = self.tree.invisibleRootItem()
            for i in range(root.childCount()):
                for j in range(root.child(i).childCount()):
                    it = root.child(i).child(j)
                    if it.data(0, Qt.ItemDataRole.UserRole):
                        yield (it.data(0, Qt.ItemDataRole.UserRole), it.text(3)), it

        def like(self, other):
            """After a refresh: same place on screen, same ticks for everything whose version did not change."""
            self.setGeometry(other.geometry())
            ticks = {key: it.checkState(0) for key, it in other._rows()}
            for key, it in self._rows():
                it.setCheckState(0, ticks.get(key, it.checkState(0)))

        def picked(self):
            out = []
            root = self.tree.invisibleRootItem()
            for i in range(root.childCount()):
                pack = root.child(i)
                for j in range(pack.childCount()):
                    it = pack.child(j)
                    if it.data(0, Qt.ItemDataRole.UserRole) and it.checkState(0) == Qt.CheckState.Checked:
                        out.append(it.data(0, Qt.ItemDataRole.UserRole))
            return out

    class LewdAddonManager(mobase.IPluginTool):
        def __init__(self):
            super().__init__()
            self._org = None
            self._parent = None
            self._manifest = self._banner = None

        # --- plugin boilerplate
        def init(self, organizer):
            self._org = organizer
            organizer.onUserInterfaceInitialized(lambda win: (QTimer.singleShot(3000, lambda: self._check_markers(True)),
                                                              QTimer.singleShot(6000, lambda: self._check_exes(False))))
            organizer.onAboutToRun(self._on_about_to_run)
            ml = organizer.modList()
            if hasattr(ml, "onModInstalled"):
                ml.onModInstalled(lambda mod: QTimer.singleShot(1500, self._check_markers))
            return True

        def name(self):
            return "LEWD Addon Manager"

        def author(self):
            return "LEWD"

        def description(self):
            return ("Downloads and installs the optional parts of LEWD mods (camos, baked scopes, HD icons, LEWD ASS "
                    "modules) from GitHub, each as its own mod. Offers what you ticked in a LEWD installer and tells you "
                    "about new versions. Open it from Tools > LEWD Addons.")

        def version(self):
            p = [int(x) for x in __version__.split(".")]
            return mobase.VersionInfo(p[0], p[1], p[2], mobase.ReleaseType.FINAL)

        def settings(self):
            return [mobase.PluginSetting("manifest_url", "Addon list URL (https:// or file:///)", DEFAULT_MANIFEST),
                    mobase.PluginSetting("ask_on_start", "Offer addons picked in a FOMOD", True),
                    mobase.PluginSetting("check_updates", "Tell me about new addon versions when MO2 starts", True),
                    mobase.PluginSetting("hd_icons", "Install the HD icons that come with addons", True),
                    mobase.PluginSetting("test_builds", "Testers: offer test builds when this PC's GitHub sign-in has "
                                         "access to the private LEWD staging repo", False),
                    mobase.PluginSetting("exes_updates", "Offer new LEWD Modded Exes when MO2 starts", True),
                    mobase.PluginSetting("use_lewd_exes", "Start the LEWD Modded Exes (bin_lewd) in place of the "
                                         "stock exes in bin", True),
                    mobase.PluginSetting("exes_manifest_url", "LEWD Modded Exes release info URL (empty = from the "
                                         "addon list)", "")]

        def displayName(self):
            return "LEWD Addons"

        def tooltip(self):
            return ("Download optional parts of LEWD mods (camos, scopes, HD icons, LEWD ASS modules) "
                    "and see what is new")

        def icon(self):
            return QIcon()

        def setParentWidget(self, widget):
            self._parent = widget

        # --- helpers
        def _mods_dir(self):
            return Path(self._org.modsPath())

        def _active(self):
            ml = self._org.modList()
            return {m for m in ml.allMods() if ml.state(m) & mobase.ModState.ACTIVE}

        def _load_manifest(self, fresh=False):
            url = self._org.pluginSetting(self.name(), "manifest_url") or DEFAULT_MANIFEST
            if url in OLD_MANIFESTS:
                url = DEFAULT_MANIFEST
            _tester[0] = bool(self._org.pluginSetting(self.name(), "test_builds"))
            override = Path(__file__).with_suffix(".url")  # dev/test: lewd_addon_manager.url next to the plugin
            if url == DEFAULT_MANIFEST and override.is_file():
                url = override.read_text("utf-8").strip() or url
            public = staging = err = None
            try:
                public = fetch_manifest(url, fresh=fresh)
            except Exception as e:
                err = e
            if self._org.pluginSetting(self.name(), "test_builds"):
                surl = staging_asset_url("index.json", "addons-")
                if surl:
                    try:
                        staging = fetch_manifest(surl)
                    except Exception:
                        staging = None
            if public is None and staging is None:
                raise err
            self._manifest = merge_manifests(public, staging)
            github_downloads(fresh)  # here, because at start this runs in the background
            self._banner = fetch_banner(self._manifest, Path(self._org.downloadsPath()) / "LEWD addons") or (
                self._banner if fresh else None)
            return self._manifest

        def _check_markers(self, startup=False):
            """Load the addon list in the background (MO2 stays responsive), then offer
            (a) addons a FOMOD asked for that are not installed, (b) newer versions of installed addons
            (e.g. new scopes in a growing collection). Declined offers are remembered per id@version."""
            wants = wanted_markers(self._mods_dir()) if self._org.pluginSetting(self.name(), "ask_on_start") else {}
            updates_on = bool(self._org.pluginSetting(self.name(), "check_updates"))
            if not wants and not (startup and updates_on):
                return
            box = {}

            def work():
                try:
                    box["m"] = self._load_manifest()
                except Exception as e:
                    box["e"] = e

            t = threading.Thread(target=work, daemon=True)
            t.start()
            timer = QTimer(self._parent)

            def poll():
                if t.is_alive():
                    return
                timer.stop()
                timer.deleteLater()
                if "e" in box:
                    if wants:  # stay quiet about a failed update check, but not about picked addons
                        QMessageBox.warning(self._parent, "LEWD Addons", "Your mods asked for addons, but the "
                                            "addon list could not be loaded:\n%s" % box["e"])
                    return
                if startup and updates_on and self._offer_plugin_update(box["m"], once=True):
                    return  # restart first, the new version makes the other offers
                self._offer(box["m"], wants, updates_on)

            timer.timeout.connect(poll)
            timer.start(250)

        def _offer(self, manifest, wants, updates_on):
            installed = scan_mods(self._mods_dir(), manifest, self._active())
            by_id = {a["id"]: a for a in manifest.get("addons", []) if a.get("url")}
            dismissed = set(json.loads(self._org.persistent(self.name(), "dismissed", "[]") or "[]"))
            offers = []
            for aid in wants:
                if aid not in installed and aid in by_id:
                    offers.append("%s@%s" % (aid, by_id[aid]["version"]))
            if updates_on:
                for aid, have in installed.items():
                    a = by_id.get(aid)
                    if a and vtuple(a["version"]) > vtuple(have["version"]):
                        offers.append("%s@%s" % (aid, a["version"]))
                offers += ["%s@%s" % (a["id"], a["version"]) for a in page_updates(manifest, installed)]
            offers = [o for o in offers if o not in dismissed and o.split("@")[0] not in dismissed]
            if not offers:
                return
            ids = [o.split("@")[0] for o in offers]
            dlg = AddonDialog(self._parent, manifest, installed, preselect=ids, banner=self._banner,
                              intro="New downloads for your LEWD mods: the ones you picked in an installer and "
                                    "newer versions of what you have. Copies you installed by hand in a "
                                    "different version are listed too, but not ticked. Close = don't ask again "
                                    "for these versions; Tools -> LEWD Addons always shows everything.")
            if dlg.exec():
                self._install(dlg.picked(), manifest, installed)
            else:
                self._org.setPersistent(self.name(), "dismissed", json.dumps(sorted(dismissed | set(offers))))

        # --- main entry (Tools menu)
        def display(self):
            try:
                manifest = self._load_manifest()
            except Exception as e:
                QMessageBox.warning(self._parent, "LEWD Addons", "Could not load the addon list:\n%s" % e)
                return
            if self._offer_plugin_update(manifest):
                return
            wants, intro, before = set(wanted_markers(self._mods_dir())), None, None
            while True:
                installed = scan_mods(self._mods_dir(), manifest, self._active())
                dlg = AddonDialog(self._parent, manifest, installed, preselect=wants, intro=intro, refresh=True,
                                  exes_cb=self._exes_panel if self._exes_available() else None, banner=self._banner)
                if before:
                    dlg.like(before)
                result = dlg.exec()
                if result != AddonDialog.REFRESH:
                    break
                before = dlg
                try:
                    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                    try:
                        manifest = self._load_manifest(fresh=True)
                    finally:
                        QApplication.restoreOverrideCursor()
                except Exception as e:
                    QMessageBox.warning(self._parent, "LEWD Addons", "Could not load the addon list:\n%s" % e)
                    continue
                if self._offer_plugin_update(manifest):
                    return
                intro = "List refreshed at %s. Tick the addons to install or update." % time.strftime("%H:%M:%S")
            if result:
                self._install(dlg.picked(), manifest, installed)

        def _dismissed(self):
            return set(json.loads(self._org.persistent(self.name(), "dismissed", "[]") or "[]"))

        def _offer_plugin_update(self, manifest, once=False):
            """Offer a newer plugin. once: a version the player said no to is not offered again. -> True if updated"""
            p = manifest.get("plugin") or {}
            if not p.get("url") or not p.get("sha256") or vtuple(p.get("version")) <= vtuple(__version__):
                return False
            key = "plugin@%s" % p["version"]
            if once and key in self._dismissed():
                return False
            news = ("\n\n" + p["news"]) if p.get("news") else ""
            if QMessageBox.question(self._parent, "LEWD Addons",
                                    "LEWD Addon Manager %s is available (you have %s). Update now?%s"
                                    % (p["version"], __version__, news)) != QMessageBox.StandardButton.Yes:
                if once:
                    self._org.setPersistent(self.name(), "dismissed", json.dumps(sorted(self._dismissed() | {key})))
                return False
            try:
                me = Path(__file__)
                tmp = download(p["url"], me.with_suffix(".new"), p["sha256"])
                os.replace(tmp, me)
                QMessageBox.information(self._parent, "LEWD Addons", "Updated. Restart MO2 to use the new version.")
                return True
            except Exception as e:
                QMessageBox.warning(self._parent, "LEWD Addons", "Update failed:\n%s" % e)
                return False

        def _install(self, picked, manifest, installed):
            todo, problems = resolve(picked, manifest, installed)
            if problems:
                QMessageBox.warning(self._parent, "LEWD Addons", "\n".join(problems))
            if not todo:
                return
            total = sum(a.get("size", 0) for a in todo)
            retire = replaced_mods([(a, a["mod_name"]) for a in todo], installed)
            if QMessageBox.question(self._parent, "LEWD Addons",
                                    "Download and install %d addon(s), %s?\n\n%s%s"
                                    % (len(todo), human(total), "\n".join(a.get("name", a["id"]) for a in todo),
                                       ("\n\nThese older mods will be unticked:\n" + "\n".join(retire))
                                       if retire else "")
                                    ) != QMessageBox.StandardButton.Yes:
                return
            dl_dir = Path(self._org.downloadsPath()) / "LEWD addons"
            state = {"i": 0, "done": 0, "total": 0, "error": None, "files": [], "finished": False,
                     "installed": installed}
            cancel = threading.Event()

            def work():
                try:
                    for i, a in enumerate(todo):
                        state.update(i=i, done=0, total=a.get("size", 0))
                        if not a.get("sha256"):
                            raise ValueError("%s has no checksum in the addon list" % a["id"])
                        name = a.get("file") or "%s-%s.zip" % (a["id"], a["version"])
                        f = download(a["url"], dl_dir / name, a.get("sha256"),
                                     progress=lambda d, t: state.update(done=d, total=t or state["total"]),
                                     cancel=cancel)
                        state["files"].append((a, f))
                except Exception as e:
                    state["error"] = e
                state["finished"] = True

            pd = QProgressDialog("Downloading...", "Cancel", 0, 1000, self._parent)
            pd.setWindowTitle("LEWD Addons")
            pd.setWindowModality(Qt.WindowModality.WindowModal)
            pd.canceled.connect(cancel.set)
            threading.Thread(target=work, daemon=True).start()
            timer = QTimer(pd)

            def tick():
                a = todo[min(state["i"], len(todo) - 1)]
                pd.setLabelText("%s (%d/%d)\n%s / %s" % (a.get("name", a["id"]), state["i"] + 1, len(todo),
                                                          human(state["done"]), human(state["total"])))
                pd.setValue(int(1000 * state["done"] / state["total"]) if state["total"] else 0)
                if state["finished"]:
                    timer.stop()
                    pd.close()
                    self._after_download(state)

            timer.timeout.connect(tick)
            timer.start(200)
            pd.show()

        def _after_download(self, state):
            if state["error"] and not isinstance(state["error"], InterruptedError):
                QMessageBox.warning(self._parent, "LEWD Addons", "Download failed:\n%s" % state["error"])
            done = []
            for a, f in state["files"]:
                try:
                    if zip_has_fomod(f):
                        mod = self._org.installMod(str(f), a["mod_name"])
                        if mod is not None:
                            write_id(Path(self._mods_dir()) / mod.name(), a)
                            done.append((a, mod.name()))
                    else:
                        extract_mod(f, self._mods_dir(), a, bool(self._org.pluginSetting(self.name(), "hd_icons")))
                        done.append((a, a["mod_name"]))
                except Exception as e:
                    QMessageBox.warning(self._parent, "LEWD Addons", "Installing %s failed:\n%s" % (a["mod_name"], e))
            if not done:
                return
            self._org.refresh(True)
            replaced = replaced_mods(done, state["installed"])
            QTimer.singleShot(1500, lambda: self._place(done, replaced, 0))

        def _place(self, done, replaced, attempt):
            """Enable each new mod and put it right below (= after, wins over) the mod it belongs to."""
            ml = self._org.modList()
            names = set(ml.allMods())
            if any(n not in names for _, n in done) and attempt < 10:
                QTimer.singleShot(1000, lambda: self._place(done, replaced, attempt + 1))
                return
            installed = scan_mods(self._mods_dir(), self._manifest or {}, self._active())
            woke = []
            for a, n in done:
                if n not in names:
                    continue
                base = installed.get(a.get("after", ""), {})
                after = base.get("mod")
                if after and after in names:
                    if not base.get("active") and after not in woke:
                        ml.setActive(after, True)  # MO2 leaves a fresh FOMOD install unticked
                        woke.append(after)
                    ml.setPriority(n, ml.priority(after) + 1)
                ml.setActive(n, True)
            retired = []
            for old, new in sorted(replaced.items(), key=lambda on: ml.priority(on[0]) if on[0] in names else -1):
                if old in names and new in names:  # the last one wins: the new mod takes the highest place of them
                    ml.setPriority(new, ml.priority(old))
                    ml.setActive(old, False)
                    retired.append(old)
            for a, n in done:  # a bigger mod that bundles an old copy stays ticked, so the new files must win over it
                rule = a.get("detect") or {}
                if n not in names or not rule.get("max_files"):
                    continue
                over = [ml.priority(m) for m in self._active() if m != n and m in names
                        and (Path(self._mods_dir()) / m / rule["file"]).is_file()]
                if over and max(over) > ml.priority(n):
                    ml.setPriority(n, max(over))
            # rebuild MO2's file tree: without it the new mods have no "origin" yet and the next drag/toggle of
            # them raises "invalid origin name" (seen 2026-10-13)
            self._org.refresh(True)
            QMessageBox.information(self._parent, "LEWD Addons",
                                    "Installed and enabled:\n" + "\n".join(n for _, n in done) +
                                    ("\n\nAlso ticked (it was installed but not enabled):\n" + "\n".join(woke)
                                     if woke else "") +
                                    ("\n\nUnticked, because the new version replaces it (you can delete it):\n"
                                     + "\n".join(retired) if retired else ""))


        # --- LEWD Modded Exes
        def _game_dir(self):
            return Path(self._org.managedGame().gameDirectory().absolutePath())

        def _exes_url(self):
            """Where the public exes come from, or "" while they are not released to everybody."""
            own = self._org.pluginSetting(self.name(), "exes_manifest_url")
            if own and own != EXES_MANIFEST:  # EXES_MANIFEST was the stored default in 0.4.0
                return own
            return ((self._manifest or {}).get("exes") or {}).get("url") or ""

        def _exes_available(self):
            return bool(self._exes_url() or _tester[0] or exes_installed(self._game_dir()))

        def _fetch_best_exes(self):
            """Public lewd-exes.json, or the staging one when this PC has tester access and it is newer.
            The url it came from is kept in manifest["_url"] (the zip is next to it)."""
            best, err = None, ValueError("The LEWD Modded Exes are not released yet.")
            if self._manifest is None:
                self._load_manifest()
            try:
                if not self._exes_url():
                    raise err
                best = fetch_exes_manifest(self._exes_url())
                best["_url"] = self._exes_url()
            except Exception as e:
                err = e
            if self._org.pluginSetting(self.name(), "test_builds"):
                surl = staging_asset_url("lewd-exes.json", "exes-")
                if surl:
                    try:
                        st = fetch_exes_manifest(surl)
                        if best is None or vtuple(st["version"]) > vtuple(best["version"]):
                            st["_url"], st["test"] = surl, True
                            best = st
                    except Exception:
                        pass
            if best is None:
                raise err
            return best

        def _on_about_to_run(self, path, *rest):
            """MO2 is about to start bin/X.exe: start bin_lewd/X.exe instead when it exists and the setting is on."""
            try:
                if not self._org.pluginSetting(self.name(), "use_lewd_exes") or EXES_MOD not in self._active():
                    return True  # without its gamedata mod the LEWD exe must not start
                target = exes_redirect(self._game_dir(), path)
                if target is None:
                    return self._stock_exe_ok(Path(path).name)
                args = rest[1] if len(rest) >= 2 and isinstance(rest[1], str) else ""
                self._org.startApplication(str(target), [args] if args else [], str(target.parent))
                return False
            except Exception:
                return True  # any problem: let the stock exe run

        def _stock_exe_ok(self, exe):
            """The LEWD exes are on, but this start can't use them. -> False when the player calls it off"""
            pick = 'Pick "Anomaly (DX11-AVX)" or "Anomaly (DX11)" on the right in MO2 instead'
            if exe.lower() == "anomalylauncher.exe":
                if "exes@launcher" not in self._dismissed():
                    self._org.setPersistent(self.name(), "dismissed",
                                            json.dumps(sorted(self._dismissed() | {"exes@launcher"})))
                    QMessageBox.information(self._parent, "LEWD Modded Exes",
                                            "The launcher is fine for settings and for clearing the shader cache, but the "
                                            "game it starts is not the LEWD exe. %s to play." % pick)
                return True
            if re.fullmatch(r"anomalydx(8|9|10)(avx)?\.exe", exe.lower()):
                return QMessageBox.question(self._parent, "LEWD Modded Exes",
                                            "There is no LEWD exe for DirectX 8, 9 and 10. Your own exe would run with the "
                                            "LEWD gamedata, which can crash. %s, or switch to the stock exes in Tools > LEWD "
                                            "Addons.\n\nStart anyway?" % pick) == QMessageBox.StandardButton.Yes
            return True

        def _check_exes(self, manual):
            """Load lewd-exes.json in the background, then offer an install/update (never a downgrade)."""
            if not manual and not self._org.pluginSetting(self.name(), "exes_updates"):
                return
            box = {}

            def work():
                try:
                    box["m"] = self._fetch_best_exes()
                except Exception as e:
                    box["e"] = e

            t = threading.Thread(target=work, daemon=True)
            t.start()
            timer = QTimer(self._parent)

            def poll():
                if t.is_alive():
                    return
                timer.stop()
                timer.deleteLater()
                if "e" in box:
                    if manual:
                        QMessageBox.warning(self._parent, "LEWD Modded Exes", "Could not load the release info:\n%s" % box["e"])
                    return
                self._offer_exes(box["m"], manual)

            timer.timeout.connect(poll)
            timer.start(250)

        def _offer_exes(self, manifest, manual):
            have = exes_installed(self._game_dir())
            new = manifest["version"]
            if have and vtuple(new) <= vtuple(have):
                if manual:
                    QMessageBox.information(self._parent, "LEWD Modded Exes", "You have the newest build (%s)." % have)
                return
            # Updates are asked once per version; the first install only once ever (or when a mod asks for it
            # with the FOMOD marker lewd_addons/want/lewd.exes). The LEWD Addons window can always install.
            wanted = "lewd.exes" in wanted_markers(self._mods_dir())
            key = ("exes@" + new) if have else ("exes@first" if not wanted else "exes@want@" + new)
            dismissed = set(json.loads(self._org.persistent(self.name(), "dismissed", "[]") or "[]"))
            if not manual and key in dismissed:
                return
            if manifest.get("test"):
                new += " (TEST BUILD)"
            if have:
                text = "LEWD Modded Exes %s is out (you have %s). Update now?" % (new, have)
            else:
                text = ("Install the LEWD Modded Exes %s?\n\nThis is a replacement for the game's exe: the Modded Exes plus "
                        "engine changes that some LEWD mods use. It is optional.\n\nYour own exes in the bin folder are "
                        "not touched, the LEWD ones go into a new folder, bin_lewd. MO2 then runs the LEWD exe when you "
                        "start the game. You can switch back any time in Tools > LEWD Addons > LEWD Modded Exes." % new)
            if QMessageBox.question(self._parent, "LEWD Modded Exes", text) != QMessageBox.StandardButton.Yes:
                if not manual:
                    self._org.setPersistent(self.name(), "dismissed", json.dumps(sorted(dismissed | {key})))
                return
            self._install_exes(manifest)

        def _install_exes(self, manifest):
            url = exes_zip_url(manifest.get("_url") or self._exes_url(), manifest)
            dl_dir = Path(self._org.downloadsPath()) / "LEWD addons"
            game, mods = self._game_dir(), self._mods_dir()
            state = {"done": 0, "total": 0, "error": None, "version": None, "finished": False}
            cancel = threading.Event()

            def work():
                try:
                    f = download(url, dl_dir / manifest["zip"], None,
                                 progress=lambda d, t: state.update(done=d, total=t), cancel=cancel)
                    pkg = exes_extract(f, manifest, dl_dir / "lewd_exes_unpacked")
                    state["version"] = exes_install(game, mods, pkg, manifest)
                    shutil.rmtree(pkg, ignore_errors=True)
                except Exception as e:
                    state["error"] = e
                state["finished"] = True

            pd = QProgressDialog("Downloading LEWD Modded Exes...", "Cancel", 0, 1000, self._parent)
            pd.setWindowTitle("LEWD Modded Exes")
            pd.setWindowModality(Qt.WindowModality.WindowModal)
            pd.canceled.connect(cancel.set)
            threading.Thread(target=work, daemon=True).start()
            timer = QTimer(pd)

            def tick():
                pd.setLabelText("LEWD Modded Exes %s\n%s / %s" % (manifest["version"], human(state["done"]),
                                                                  human(state["total"])))
                pd.setValue(int(1000 * state["done"] / state["total"]) if state["total"] else 0)
                if state["finished"]:
                    timer.stop()
                    pd.close()
                    if state["error"]:
                        if not isinstance(state["error"], InterruptedError):
                            QMessageBox.warning(self._parent, "LEWD Modded Exes",
                                                "Install failed, your game was not changed:\n%s" % state["error"])
                        return
                    self._org.refresh(True)
                    QTimer.singleShot(1500, lambda: self._place_exes_mod(state["version"], 0))

            timer.timeout.connect(tick)
            timer.start(200)
            pd.show()

        def _place_exes_mod(self, version, attempt):
            ml = self._org.modList()
            if EXES_MOD not in set(ml.allMods()) and attempt < 10:
                QTimer.singleShot(1000, lambda: self._place_exes_mod(version, attempt + 1))
                return
            if EXES_MOD in set(ml.allMods()):
                ml.setActive(EXES_MOD, bool(self._org.pluginSetting(self.name(), "use_lewd_exes")))
                ml.setPriority(EXES_MOD, 0)  # lowest: every other mod wins over its files
                self._org.refresh(True)
            QMessageBox.information(self._parent, "LEWD Modded Exes",
                                    "LEWD Modded Exes %s installed.\n\nStart the game from MO2 as usual. On the first "
                                    "install, clear the shader cache once in the Anomaly launcher." % version)

        def _exes_panel(self):
            game = self._game_dir()
            have = exes_installed(game) or "not installed"
            on = bool(self._org.pluginSetting(self.name(), "use_lewd_exes"))
            box = QMessageBox(self._parent)
            box.setWindowTitle("LEWD Modded Exes")
            box.setText("Installed: %s\nStarting: %s exes" % (have, "LEWD (bin_lewd)" if on else "stock (bin)"))
            b_check = box.addButton("Install / update", QMessageBox.ButtonRole.AcceptRole)
            b_toggle = box.addButton("Use stock exes" if on else "Use LEWD exes", QMessageBox.ButtonRole.ActionRole)
            b_back = box.addButton("Roll back", QMessageBox.ButtonRole.ActionRole)
            b_back.setEnabled((game / (EXES_BIN + ".prev")).is_dir())
            box.addButton(QMessageBox.StandardButton.Close)
            box.exec()
            clicked = box.clickedButton()
            if clicked == b_check:
                self._check_exes(True)
            elif clicked == b_toggle:
                self._org.setPluginSetting(self.name(), "use_lewd_exes", not on)
                if EXES_MOD in set(self._org.modList().allMods()):  # the stock exes must not get our gamedata
                    self._org.modList().setActive(EXES_MOD, not on)
            elif clicked == b_back:
                try:
                    v = exes_rollback(game, self._mods_dir())
                    self._org.refresh(True)
                    QMessageBox.information(self._parent, "LEWD Modded Exes", "Rolled back to %s." % (v or "the previous build"))
                except Exception as e:
                    QMessageBox.warning(self._parent, "LEWD Modded Exes", str(e))


def createPlugin():
    return LewdAddonManager()
