# ballpaddle
A small game crafted for my classmate.
# Ball Paddle

A Python + Pygame game combining **breakout / brick-breaker**, **roguelike upgrades**, and **LAN 1v1 battle**, designed as a small multiplayer game for students.

## Features

- **Single-player roguelike mode**: 5 levels; clear the bricks to pick 1 of 3 random upgrades
- **LAN 1v1 multiplayer**: UDP broadcast auto-discovery + TCP real-time state sync
- **Special bricks**: multi-HP bricks, explosive bricks (area damage), and unbreakable bricks
- **Combo & multiplier system**: chain brick breaks to build a combo and score multiplier
- **Power-up drops**: longer paddle, multiball, extra life, slow ball, double score
- **Local high-score save**: XOR-encrypted `save.dat` with magic header and checksum
- **Auto window layout**: automatically places host and client windows side by side on Windows

## Requirements

- Python 3.8+
- Only third-party dependency: `pygame`

```bash
pip install pygame
```

> Note: Window positioning and Chinese font loading are optimized for Windows. Other platforms fall back to default fonts and window positions.

## Quick Start

```bash
python main.py
```

Main menu controls:

| Key | Action |
| --- | --- |
| `Space` | Start single-player mode |
| `H` | Host a LAN battle room |
| `C` | Scan LAN hosts and join a battle |
| `ESC` | Quit / cancel current network action |

## Controls

### Single-player
- **Mouse movement**: move the paddle
- **1 / 2 / 3**: choose an upgrade after clearing a level
- **R**: restart after game over / victory
- **ESC**: quit the game

### LAN Battle
- **P1 (Host)**: controls the left half of the screen
- **P2 (Client)**: controls the right half of the screen
- **Y / N**: accept / reject an incoming challenge request
- **↑ ↓ / Enter**: select a host from the scan list and connect
- **R**: play again after the match ends
- **ESC**: disconnect and return to menu

## Gameplay Mechanics

### Upgrades (choose 1 of 3 after clearing a level)
| Upgrade | Effect |
| --- | --- |
| Longer Paddle | Paddle width +30 (max 220) |
| Multiball | Spawn an extra ball for every active ball |
| Extra Life | Gain 1 life |
| Slow Ball | Ball speed -10% (min 3.5) |
| Double Score | Double the score multiplier |
| Fewer Bricks | Randomly reduce bricks in the next level |

### Brick Types
- **Normal**: 1–3 HP; darkened as damaged
- **Explosive**: destroys breakable bricks within radius 110 when broken
- **Unbreakable**: only bounces the ball and does not count toward clearing the level

### Power-up Drops (15% chance when breaking a brick)
| Color | Drop | Effect |
| --- | --- | --- |
| Blue | Longer Paddle | Paddle width +20 |
| Purple | Multiball | Split all active balls |
| Red | Extra Life | Gain 1 life |
| Cyan | Slow Ball | Ball speed -10% |
| Yellow | Double Score | Temporary x2 multiplier until the paddle is hit |

### Battle Scoring Rules
- Ball color indicates the **last hitter** (P1 blue / P2 green)
- Breaking a brick awards points to the last hitter
- When a ball falls off the bottom, the **last hitter loses 1 life**
- A player loses when their lives reach 0; if all bricks are cleared, the higher score wins

## LAN Multiplayer Notes

- **Game communication port**: TCP `9876`
- **Auto-discovery port**: UDP `9877` (host broadcasts every 1 second; no heartbeat for 3.5 seconds means offline)
- Both players must be on the **same LAN / hotspot**
- If the host cannot be discovered, check that Windows Firewall allows Python on UDP `9877` and TCP `9876`

## Save File

The high score is stored in `save.dat` next to the script:
- Fixed size: 16 bytes
- XOR-encrypted with magic `BDUN`, version number, and checksum
- Invalid or corrupted files are treated as score 0

## Project Structure

```text
.
├── main.py      # Main game: menu, gameplay, networking, save system, rendering
├── save.dat     # Auto-generated high-score save file
└── README.md
```

## License

This project is licensed under the Apache-2.0 License.
