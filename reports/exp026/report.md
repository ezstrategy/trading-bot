# EXP-026: closer exits for the live London breakout

- **data**: MT5 XAUUSD M5 2015-01-02 to 2026-12-03 13:00 UTC (836,514 candles); H4 broker candles, extended from M5 after 2026-11-26
- **entries**: 2158 live London breakout trades (strategy/london.py), reproduced trade for trade
- **costs**: spread floor $0.08 (simulated) + historical bar spread above it + 2 pt slippage per fill (GUESS), commission 0, no swap
- **risk**: 0.5% per trade for drawdown (all London signals are UNSIZABLE on $500: paper)

## 2015-2019 (development)

| variant | trades | win % | first target reached % | PF | R / trade | total R | max DD % (0.5%) | longest losing run |
|---|---|---|---|---|---|---|---|---|
| A live: 3R, BE 1R | 914 | 34.4 | 10.9 | 1.2 | 0.09 | 82.3 | 10.6 | 19 |
| B 2R, BE 1R | 914 | 37.0 | 20.8 | 1.15 | 0.066 | 60.3 | 13.7 | 15 |
| C 1.5R, BE 1R | 914 | 41.4 | 30.1 | 1.11 | 0.05 | 46.1 | 12.4 | 15 |
| D 1R, no BE | 914 | 53.3 | 46.5 | 1.06 | 0.026 | 24.0 | 16.0 | 8 |
| E half at 1R + BE, rest 3R | 914 | 53.3 | 46.5 | 1.14 | 0.061 | 55.6 | 11.2 | 8 |
| F half at 1R + BE, rest 2R | 914 | 53.3 | 46.5 | 1.12 | 0.051 | 46.7 | 11.7 | 8 |

Paired difference vs live (R per trade, block-bootstrap p that it is > 0): B -0.024 (p 0.921); C -0.040 (p 0.964); D -0.064 (p 0.985); E -0.029 (p 0.977); F -0.039 (p 0.9635)

## 2020-2022 (validation)

| variant | trades | win % | first target reached % | PF | R / trade | total R | max DD % (0.5%) | longest losing run |
|---|---|---|---|---|---|---|---|---|
| A live: 3R, BE 1R | 545 | 34.7 | 9.9 | 1.29 | 0.129 | 70.3 | 9.1 | 13 |
| B 2R, BE 1R | 545 | 36.5 | 19.6 | 1.2 | 0.086 | 46.9 | 9.9 | 11 |
| C 1.5R, BE 1R | 545 | 40.0 | 27.2 | 1.11 | 0.049 | 26.9 | 11.2 | 8 |
| D 1R, no BE | 545 | 51.2 | 44.0 | 1.06 | 0.027 | 14.6 | 8.9 | 8 |
| E half at 1R + BE, rest 3R | 545 | 51.2 | 44.0 | 1.18 | 0.08 | 43.4 | 9.0 | 8 |
| F half at 1R + BE, rest 2R | 545 | 51.2 | 44.0 | 1.14 | 0.059 | 32.2 | 8.9 | 8 |

Paired difference vs live (R per trade, block-bootstrap p that it is > 0): B -0.043 (p 0.994); C -0.080 (p 0.999); D -0.102 (p 0.999); E -0.049 (p 0.998); F -0.070 (p 0.999)

## 2023+ (main)

| variant | trades | win % | first target reached % | PF | R / trade | total R | max DD % (0.5%) | longest losing run |
|---|---|---|---|---|---|---|---|---|
| A live: 3R, BE 1R | 699 | 38.5 | 7.7 | 1.32 | 0.124 | 86.7 | 8.5 | 12 |
| B 2R, BE 1R | 699 | 39.5 | 14.3 | 1.19 | 0.073 | 51.0 | 10.9 | 12 |
| C 1.5R, BE 1R | 699 | 43.1 | 23.6 | 1.18 | 0.069 | 48.1 | 8.8 | 10 |
| D 1R, no BE | 699 | 54.1 | 42.1 | 1.21 | 0.078 | 54.5 | 7.5 | 5 |
| E half at 1R + BE, rest 3R | 699 | 54.1 | 42.1 | 1.27 | 0.104 | 72.6 | 7.2 | 5 |
| F half at 1R + BE, rest 2R | 699 | 54.1 | 42.1 | 1.21 | 0.079 | 55.3 | 8.8 | 5 |

Paired difference vs live (R per trade, block-bootstrap p that it is > 0): B -0.051 (p 1.0); C -0.055 (p 0.9975); D -0.046 (p 0.959); E -0.020 (p 0.9375); F -0.045 (p 0.9955)

## all history

| variant | trades | win % | first target reached % | PF | R / trade | total R | max DD % (0.5%) | longest losing run |
|---|---|---|---|---|---|---|---|---|
| A live: 3R, BE 1R | 2158 | 35.8 | 9.6 | 1.26 | 0.111 | 239.3 | 10.6 | 19 |
| B 2R, BE 1R | 2158 | 37.7 | 18.4 | 1.17 | 0.073 | 158.3 | 13.7 | 15 |
| C 1.5R, BE 1R | 2158 | 41.6 | 27.2 | 1.13 | 0.056 | 121.0 | 12.4 | 15 |
| D 1R, no BE | 2158 | 53.0 | 44.4 | 1.1 | 0.043 | 93.0 | 16.0 | 8 |
| E half at 1R + BE, rest 3R | 2158 | 53.0 | 44.4 | 1.19 | 0.08 | 171.7 | 11.2 | 8 |
| F half at 1R + BE, rest 2R | 2158 | 53.0 | 44.4 | 1.15 | 0.062 | 134.2 | 11.7 | 8 |

Paired difference vs live (R per trade, block-bootstrap p that it is > 0): B -0.038 (p 1.0); C -0.055 (p 1.0); D -0.068 (p 1.0); E -0.031 (p 0.999); F -0.049 (p 1.0)

## Verdict (pre-set rule)

- B 2R, BE 1R: **not better**
- C 1.5R, BE 1R: **not better**
- D 1R, no BE: **not better**
- E half at 1R + BE, rest 3R: **not better**
- F half at 1R + BE, rest 2R: **not better**

## Stress: x2 costs, 2023+ and all history

### 2023+ (main)

| variant | trades | win % | first target reached % | PF | R / trade | total R | max DD % (0.5%) | longest losing run |
|---|---|---|---|---|---|---|---|---|
| A live: 3R, BE 1R | 699 | 38.5 | 7.7 | 1.3 | 0.117 | 81.9 | 8.7 | 12 |
| B 2R, BE 1R | 699 | 39.5 | 14.3 | 1.17 | 0.066 | 46.2 | 11.2 | 12 |
| C 1.5R, BE 1R | 699 | 43.1 | 23.6 | 1.16 | 0.062 | 43.3 | 9.2 | 10 |
| D 1R, no BE | 699 | 54.1 | 42.1 | 1.19 | 0.071 | 49.7 | 7.9 | 5 |
| E half at 1R + BE, rest 3R | 699 | 54.1 | 42.1 | 1.25 | 0.097 | 67.8 | 7.4 | 5 |
| F half at 1R + BE, rest 2R | 699 | 54.1 | 42.1 | 1.19 | 0.072 | 50.5 | 9.1 | 5 |

### all history

| variant | trades | win % | first target reached % | PF | R / trade | total R | max DD % (0.5%) | longest losing run |
|---|---|---|---|---|---|---|---|---|
| A live: 3R, BE 1R | 2158 | 35.4 | 9.6 | 1.19 | 0.085 | 183.5 | 13.8 | 19 |
| B 2R, BE 1R | 2158 | 37.4 | 18.4 | 1.11 | 0.047 | 102.4 | 16.8 | 15 |
| C 1.5R, BE 1R | 2158 | 41.3 | 27.2 | 1.07 | 0.03 | 65.2 | 16.2 | 15 |
| D 1R, no BE | 2158 | 52.7 | 44.4 | 1.04 | 0.017 | 37.2 | 25.0 | 8 |
| E half at 1R + BE, rest 3R | 2158 | 52.7 | 44.4 | 1.13 | 0.054 | 115.8 | 18.4 | 8 |
| F half at 1R + BE, rest 2R | 2158 | 52.7 | 44.4 | 1.08 | 0.036 | 78.3 | 19.1 | 8 |

## Total R by year

| year | A | B | C | D | E | F |
|---|---|---|---|---|---|---|
| 2015 | +37.3 | +26.2 | +18.8 | +22.0 | +30.6 | +25.6 |
| 2016 | +19.9 | +29.6 | +26.7 | +18.3 | +19.1 | +24.5 |
| 2017 | +31.9 | +18.0 | +17.0 | +13.3 | +23.6 | +16.7 |
| 2018 | +12.5 | +12.9 | +6.8 | -12.4 | +0.6 | +1.3 |
| 2019 | -19.2 | -26.4 | -23.3 | -17.3 | -18.2 | -21.4 |
| 2020 | +17.8 | +14.9 | +12.4 | +8.8 | +13.3 | +11.8 |
| 2021 | +31.9 | +18.5 | +3.1 | +3.2 | +18.5 | +12.4 |
| 2022 | +20.6 | +13.5 | +11.4 | +2.6 | +11.6 | +8.1 |
| 2023 | +5.6 | -7.8 | -7.4 | +3.1 | +5.4 | -0.9 |
| 2024 | +29.4 | +16.5 | +15.8 | +11.4 | +21.4 | +15.0 |
| 2025 | +10.3 | +8.3 | +5.8 | +8.4 | +9.4 | +8.4 |
| 2026 | +41.3 | +34.1 | +33.9 | +31.6 | +36.5 | +32.8 |

## Walk-forward (each year: variant with the best R in all earlier years)

| year | picked | picked R | live R |
|---|---|---|---|
| 2016 | A live: 3R, BE 1R | +19.9 | +19.9 |
| 2017 | A live: 3R, BE 1R | +31.9 | +31.9 |
| 2018 | A live: 3R, BE 1R | +12.5 | +12.5 |
| 2019 | A live: 3R, BE 1R | -19.2 | -19.2 |
| 2020 | A live: 3R, BE 1R | +17.8 | +17.8 |
| 2021 | A live: 3R, BE 1R | +31.9 | +31.9 |
| 2022 | A live: 3R, BE 1R | +20.6 | +20.6 |
| 2023 | A live: 3R, BE 1R | +5.6 | +5.6 |
| 2024 | A live: 3R, BE 1R | +29.4 | +29.4 |
| 2025 | A live: 3R, BE 1R | +10.3 | +10.3 |
| 2026 | A live: 3R, BE 1R | +41.3 | +41.3 |
| total | | +202.0 | +202.1 |

## Dollar distances since 2023 (median / 90th percentile)

- stop distance: $14.59 / $53.31
- 1R target: $14.59 / $53.31
- 1.5R target: $21.89 / $79.97
- 2R target: $29.19 / $106.63
- 3R target: $43.78 / $159.94

_Research only. The live engine is unchanged. Signals only, no orders._