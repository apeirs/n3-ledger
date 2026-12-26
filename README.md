# n3-ledger

One Neo N3 account's token history (NEP-17 tokens and NEP-11 NFTs) for a date range, one row per transaction: what
moved, which NFT token ids, how much GAS was claimed, the fee this account actually paid and who paid it, and which
rows were votes or claims. Then it checks the result against the chain: opening balance + every row = closing
balance, per asset, and every token id of an indivisible NFT that moved in the range is owned at the end if its last
move was in, and not owned if it was out, or the run fails with exit code 1 (an id that only came and left within one
block is counted, and named as not compared). It also fails when the account holds a token today that moved in the range
but is missing from the node's transfer log; a missing token that is no longer held is not noticed ([Limits](#limits)). It needs a NeoGo node (the default public nodes are); see
[Requirements and limitations](#requirements-and-limitations).

```
pip install git+https://github.com/apeirs/n3-ledger
n3-ledger export NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p --from 2026-01-01 --to 2026-12-11 --csv 2026.csv
```

If `pip` refuses with `externally-managed-environment` (Debian, Arch, Homebrew), use `pipx install` with the same address.

On Windows, in PowerShell, with Python from python.org (Git is not needed):

```
py -m pip install https://github.com/apeirs/n3-ledger/archive/refs/heads/main.zip
py -m n3ledger export NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p --from 2026-01-01 --to 2026-12-11 --csv 2026.csv
```

In the commands below, write `py -m n3ledger` for `n3-ledger` and `py` for `python3`.

On macOS with Python from python.org, start `Install Certificates.command` in its Applications folder once. Without it
every node fails with `CERTIFICATE_VERIFY_FAILED`.

No Python? Open https://apeirs.github.io/n3-ledger/, enter an address and dates, download the CSV
([more](#in-the-browser)).

Public RPC only. No keys, no indexer, no dependencies beyond the Python standard library (3.10+).

It is meant as an independent cross-check for a wallet or explorer export (for example before you file taxes),
not as a replacement for Neon Wallet or an explorer.

## In the browser

https://apeirs.github.io/n3-ledger/ is the same ledger as a static page (the files in `web/`): enter an address and
dates, read the totals and events, download the CSV.
The browser asks public nodes directly: COZ's for MainNet, NSPCC's for TestNet. There is no server in between, no
wallet connection and no third-party code, and the page's content security policy lets it connect to those nodes only.
To run your own copy, in a clone of this repository:

```
python3 -m http.server --directory web 8000    # then open http://localhost:8000
```

- `web/ledger.js` is a port of `ledger.py`. `tests/test_web.py` runs it on every recorded mainnet fixture, clean and
  tampered with, and requires both CSV files and every check to be byte for byte what the Python tool gives.
- When a check fails, the page says not to use the files, and their names end in `-DOES-NOT-RECONCILE`. When a check
  could not be made, they end in `-unverified`. When the last day is not over yet, the page says up to which block time
  the lines go, and so do the file names. The command line keeps the names you give and writes a
  [note](#checks-and-exit-codes) beside the files instead.
- The page has the same blind spots as the command line. When a node says that its transfer log can miss transfers, or
  is a version that hides this, nothing counts as checked. When a node leaves transfers out without saying so, the page
  notices if a listed token no longer adds up, or if a token without a line is still held and either moved last in these
  dates or has another balance after them than before. It does not notice a token without a line that the account no
  longer holds, or one that it still holds but that came and left within the dates and moved again later, or missing
  transfers of a listed token that cancel out. The page says so beside its checks.
- A token chooses its own symbol, so symbols are shown as plain text, and one that starts like a spreadsheet formula
  gets a leading apostrophe in the CSV, as does a counterparty that does (also in the Python tool).
- Not in the page: `--json`, `--compare` and script hashes (`0x…`): there, a 0x address is more likely one of Neo X or
  Ethereum. The command line reads one as a script hash and prints which N address that is. A year of a normal account takes about 10 seconds on MainNet. For accounts
  with thousands of transactions use the command line.

## Why

A transfer list is not a ledger. Users who reconcile an N3 account from wallet or explorer exports report:

- Rows missing depending on the chosen time window, found only by comparing with an explorer by hand
  ([CityOfZion/neon-wallet-desktop#440](https://github.com/CityOfZion/neon-wallet-desktop/issues/440)).
- Every row shows a network and system fee, whether this account paid it, someone else paid it, or it was already
  shown on another row. Claims, votes and the GAS credited when NEO arrives all appear as plain transfers, and a
  vote has empty From and To fields
  ([CityOfZion/neon-wallet-desktop#451](https://github.com/CityOfZion/neon-wallet-desktop/issues/451)).

The chain has the answers, but spread over several RPC calls. The fee a sender pays is burnt in the block's
`OnPersist` step, so NeoGo's transfer log lists it with the **block** hash, not the transaction's. The GAS
credited by NEO's reward distribution is a mint inside the same transaction. A vote moves no token at all, so a
transfer list never shows it. `n3-ledger` puts those pieces back together, and then checks the
result against the account's balances before the first and after the last block.

## Output (real, mainnet)

```
$ n3-ledger export NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p --from 2026-11-24 --to 2026-11-27 --csv ledger.csv
n3-ledger NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p  2026-11-24 00:00:00Z .. 2026-11-27 23:59:59Z
  blocks 15,151,511 .. 15,261,628, 2 row(s) from 9 transfer-log entries

       block  time (UTC)            txid               kind        NEO  GAS claimed     fee paid  fee payer                           counterparty
  15,201,398  2026-11-25 19:30:14Z  0x99e26b5a08…e713  transfer  +1903  +0.00052965            0  NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w  NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w
  15,203,838  2026-11-25 21:37:27Z  0xd3c2736d05…e333  transfer   -467  +0.00464576  -0.01124309  self                                NXnGZLm1VzhioucDhx883jFPTn38biNEjW +4
                                                               -131 NEO   NXnGZLm1VzhioucDhx883jFPTn38biNEjW
                                                               -121 NEO   NWf1NLqnUEe55eq4TW3V1DwUhhhzJfrDTe
                                                               -121 NEO   NRx5qBdLkemqmdsCSnxciC7icyJNKz3o9x
                                                                -84 NEO   NffdFhB8mBQropzheq1nrxv5XEbXfsH9FE
                                                                -10 NEO   NQ6D7uurJ7nrK4NSzV4A4iyezeCUtwQmqf

  fees paid by this account 0.01124309 GAS, GAS claimed 0.00517541
  [ok  ] fees: exact fee found for each of the transactions sent by this account (1)
  [ok  ] balance NEO: opening 1 + 1436 = closing 1437
  [ok  ] balance GAS: opening 27.33331395 - 0.00606768 = closing 27.32724627
  [ok  ] other tokens: 1 more held today, none found to have moved in these dates; ignored 2 that claim a balance even for an account nobody has, as fake tokens do: 0x53186ae99546421509079d44a5383ed26e3bca44, 0xb249c1c038545a9e9d223f54accd85e457e4909e
  balances reconcile: opening + rows = closing for every asset listed above
```

- `0x99e26b5a…`: 1,903 NEO arrived. Receiving NEO paid out 0.00052965 GAS of rewards to this account (a mint in
  the same transaction). The fee was paid by the sender, so it is 0 here and the payer is named.
- `0xd3c2736d…`: one transaction with five NEO payments. Sending NEO also paid out 0.00464576 GAS of rewards. This
  account was the sender and paid sysfee 0.01079625 + netfee 0.00044684 = 0.01124309 GAS. The node logs that burn
  under the block hash `0x0024dd47…`; `n3-ledger` finds the account's own transaction in that block and puts the
  fee on its row.

Claims and votes, from the same account in July:

```
       block  time (UTC)            txid               kind       NEO  GAS claimed     fee paid  fee payer  counterparty
  11,772,507  2026-07-23 23:04:08Z  0xd4f419a8be…adab  claim        0  +0.07775854  -0.00253589  self       self-transfer
  11,772,529  2026-07-23 23:05:18Z  0x24400b8429…aee4  vote         0  +0.00003304  -0.00138191  self       vote for 02946248f71bdf14933e6735da9867e81cc9eea0b5895329aa7f71e7745cf40659
  11,790,348  2026-07-24 14:34:23Z  0xe716e7e927…4cf7  transfer  -431  +0.71280283  -0.00689019  self       NXnGZLm1VzhioucDhx883jFPTn38biNEjW +2
  ...
  [ok  ] fees: exact fee found for each of the transactions sent by this account (3)
  [ok  ] balance NEO: opening 1502 - 431 = closing 1071
  [ok  ] balance GAS: opening 1.04394716 + 0.77978642 = closing 1.82373358
  [ok  ] other tokens: 2 more held today, none found to have moved in these dates; ignored 1 that claim a balance even for an account nobody has, as fake tokens do: 0xb249c1c038545a9e9d223f54accd85e457e4909e
```

The vote moved no token, so a transfer list cannot show it. `n3-ledger` finds it through its fee burn and names
the candidate from NEO's `Vote` event.

Bigger accounts work the same way. These 32 days of an account that sends many transactions (8,153 transfer-log
entries, 2,331 own transactions, several in one block) reconcile in 1 to 2 minutes on the public COZ nodes:

```
$ n3-ledger export NdJbpKzsxT3UtHDDQnfgMWemsvuh7Tj64J --from 2026-11-01 --to 2026-12-02 --csv ledger.csv
  blocks 14,522,090 .. 15,398,900, 3824 row(s) from 8153 transfer-log entries
  ...
  [ok  ] fees: exact fee found for each of the transactions sent by this account (2331)
  [ok  ] balance NEO: opening 0 + 661742 = closing 661742
  [ok  ] balance GAS: opening 0 + 794733.43499131 = closing 794733.43499131
```

### CSV

```
block,time_utc,txid,kind,NEO,GAS,gas_claimed,fee_paid_gas,fee_payer,fee_paid_by_this_account,transfers,notes
15201398,2026-11-25 19:30:14Z,0x99e26b5a08fab7aa45bab67748779c025c36483711f7f87d8e88079e07e5e713,transfer,1903,0,0.00052965,0,NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w,no,NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w +1903 NEO,
15203838,2026-11-25 21:37:27Z,0xd3c2736d0563e23b8dbeb05bd5112e5ff5b19a4f33ec09c76d49c61f23e7e333,transfer,-467,0,0.00464576,0.01124309,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,yes,NXnGZLm1VzhioucDhx883jFPTn38biNEjW -131 NEO; NWf1NLqnUEe55eq4TW3V1DwUhhhzJfrDTe -121 NEO; NRx5qBdLkemqmdsCSnxciC7icyJNKz3o9x -121 NEO; NffdFhB8mBQropzheq1nrxv5XEbXfsH9FE -84 NEO; NQ6D7uurJ7nrK4NSzV4A4iyezeCUtwQmqf -10 NEO,
```

One row per transaction, one column per token that moved. Amounts are exact decimals, never floats.

- The token columns (`NEO`, `GAS`, …) hold transfers in minus transfers out, without fees and without claimed GAS.
- `gas_claimed`: GAS rewards paid to this account in the transaction (manual claim, vote, or any NEO balance change).
- `fee_paid_gas`: what this account paid for the transaction (system + network fee). It is 0 when someone else
  sent the transaction; `fee_payer` then names who paid.
- The account's GAS balance changed by `GAS + gas_claimed - fee_paid_gas` on that row.
- `transfers` lists every payment of the row with its counterparty.

`--json` writes the same rows, the events (below), opening and closing balances and the checks.

### Event export (`--events FILE`)

The same ledger, one line per event instead of one row per transaction, in the layout a user asked for in
[CityOfZion/neon-wallet-desktop#451](https://github.com/CityOfZion/neon-wallet-desktop/issues/451): an explicit
event name, From and To, no 0-token lines (a transfer of 0 tokens is left out, its fee is kept), and the fee listed
once, only when this account paid it.

```
$ n3-ledger export NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p --from 2026-07-23 --to 2026-07-24 -q --events events.csv
$ cat events.csv
block,time_utc,txid,event,from,to,amount,asset,fee_gas,fee_paid_by,notes,token_id
11772507,2026-07-23 23:04:08Z,0xd4f419a8be3357342b5f6d4b01f5ada3802c448e459b5c236c5643418302adab,GAS CLAIMED,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,0.07775854,GAS,0.00253589,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,,
11772529,2026-07-23 23:05:18Z,0x24400b8429ca4cfaad69d3ee489a2b605423a84986a1220e76178f3a87b5aee4,VOTE,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,0,,0.00138191,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,vote for 02946248f71bdf14933e6735da9867e81cc9eea0b5895329aa7f71e7745cf40659,
11772529,2026-07-23 23:05:18Z,0x24400b8429ca4cfaad69d3ee489a2b605423a84986a1220e76178f3a87b5aee4,GAS CREDITED,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,0.00003304,GAS,0,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,,
11790348,2026-07-24 14:34:23Z,0xe716e7e927ba81a3044dbbd0f1dadbce43b00c8a462c5156bf877b41138d4cf7,SENT,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,NXnGZLm1VzhioucDhx883jFPTn38biNEjW,-136,NEO,0.00689019,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,,
11790348,2026-07-24 14:34:23Z,0xe716e7e927ba81a3044dbbd0f1dadbce43b00c8a462c5156bf877b41138d4cf7,SENT,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,NRx5qBdLkemqmdsCSnxciC7icyJNKz3o9x,-115,NEO,0,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,,
11790348,2026-07-24 14:34:23Z,0xe716e7e927ba81a3044dbbd0f1dadbce43b00c8a462c5156bf877b41138d4cf7,SENT,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,NQ6D7uurJ7nrK4NSzV4A4iyezeCUtwQmqf,-180,NEO,0,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,,
11790348,2026-07-24 14:34:23Z,0xe716e7e927ba81a3044dbbd0f1dadbce43b00c8a462c5156bf877b41138d4cf7,GAS CREDITED,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,0.71280283,GAS,0,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,,
```

Receiving NEO (`0x99e26b5a…`, November) gives two lines, both with fee 0 and the sender named as the payer:

```
15201398,2026-11-25 19:30:14Z,0x99e26b5a08fab7aa45bab67748779c025c36483711f7f87d8e88079e07e5e713,RECEIVED,NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,1903,NEO,0,NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w,,
15201398,2026-11-25 19:30:14Z,0x99e26b5a08fab7aa45bab67748779c025c36483711f7f87d8e88079e07e5e713,GAS CREDITED,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p,0.00052965,GAS,0,NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w,,
```

| event          | meaning                                                                                          |
|----------------|--------------------------------------------------------------------------------------------------|
| `SENT`         | a token left this account (`amount` negative); one line per payment                              |
| `RECEIVED`     | a token arrived (`amount` positive)                                                              |
| `GAS CLAIMED`  | this account sent a claim (a 0-NEO transfer to itself); the GAS it got                            |
| `GAS CREDITED` | GAS rewards that came with something else: NEO sent or received, a vote                          |
| `VOTE`         | this account voted; `amount` 0, the candidate in `notes`, then a `GAS CREDITED` line             |
| `FEE`          | this account sent a transaction that moved no token, or one that faulted: only the fee            |
| `BLOCK REWARD` | committee/validator GAS minted at block level (`txid` is the block hash)                          |

- `fee_gas` is on the first line of a transaction this account sent and 0 on every other line, so summing the
  column gives the fees paid exactly once. `fee_paid_by` names the transaction's sender on every line; when it is
  not this account, the fee was charged elsewhere.
- `token_id` is the NFT's token id (hex) on a NEP-11 line and empty otherwise.
- Every amount and fee of the ledger appears exactly once, so the events carry the same balance check: for each
  token, opening + sum(`amount`) (minus sum(`fee_gas`) for GAS) = closing.

### Check a wallet export (`--compare FILE`)

Exporting from a wallet, then finding by hand which transactions it left out, is what
[CityOfZion/neon-wallet-desktop#440](https://github.com/CityOfZion/neon-wallet-desktop/issues/440) describes:
"The empty lines were put there manually by me whenever I found a transaction in dora that wasn't in the export."
`--compare` does that comparison. Give it the CSV that Neon Wallet's "Export CSV" saved, and the same account and
dates: every NEP-17 transaction and token is compared with the chain, as the change of this account's balance (fees
aside). The run fails with exit code 1 if anything is missing, extra or different.

Neon Wallet's export of this account for 2026, fetched on 2026-12-12 from the endpoint the wallet uses
(`api.coz.io/api/v2/unified/activity-history-csv`):

```
$ n3-ledger export NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p --from 2026-01-01 --to 2026-12-11 -q --compare neon-2026.csv
n3-ledger NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p  2026-01-01 00:00:00Z .. 2026-12-11 23:59:59Z
  blocks 8,607,569 .. 15,643,148, 18 row(s) from 66 transfer-log entries
  ...
  compared with neon-2026.csv: 53 line(s), 18 transaction(s)
         block  time (UTC)            txid                                                                asset      chain  export
    13,839,237  2026-10-06 23:05:36Z  0x4c54c75efad0aef3bd972748709bf4cc256e2891badc397ca1027a30ff1bd0b8  ngasx.com   +330       0  differs
  the export shows a network + system fee on 53 line(s); this account paid 0.07752984 GAS of it, once per transaction; 5 transaction(s) (0.3159294 GAS) were paid by their sender, not by this account
  [ok  ] fees: exact fee found for each of the transactions sent by this account (13)
  [ok  ] balance NEO: opening 0 + 947 = closing 947
  [ok  ] balance GAS: opening 0 + 27.94856135 = closing 27.94856135
  [ok  ] balance ngasx.com: opening 0 + 330 = closing 330
  [ok  ] other tokens: 0 more held today, none found to have moved in these dates; ignored 2 that claim a balance even for an account nobody has, as fake tokens do: 0x53186ae99546421509079d44a5383ed26e3bca44, 0xb249c1c038545a9e9d223f54accd85e457e4909e
  [FAIL] compare: 0 transaction(s) of the chain missing from the export, 1 with a different amount, 0 in the export but not in the ledger
  balances reconcile: opening + rows = closing for every asset listed above
error: neon-2026.csv differs from the chain (see above)
```

All 18 transactions are in the export, but the line for `0x4c54c75e…` stops after the System fee column (6 of 13
fields), so the 330 tokens this account received there are not in it. The chain side reconciles, so the
difference is in the export. The fee line answers
[#451](https://github.com/CityOfZion/neon-wallet-desktop/issues/451): of the fees the export shows on every line,
0.07752984 GAS was paid by this account (once per transaction), and 0.3159294 GAS on 5 transactions was paid by
their senders.

- `missing`: on chain, not in the export. `differs`: in both, with another amount for that token.
  `extra`: in the export, not on chain in this range (`outside --from/--to` when its date is outside the range).
- The comparison is per transaction and token, so a missing line inside a transaction (for example the GAS
  credited with a NEO transfer) shows too, not only whole missing transactions.
- Neon takes the dates in your local time zone; pass the same span, e.g. `--from 2025-01-01T00:00+01:00
  --to 2025-12-31T23:59:59+01:00`.
- Committee/validator block rewards are not in Neon's export; they are summed into one `missing` line (each one is
  in `--json`). NEP-11 lines (with a Token ID) are compared by amount per transaction and contract, and by
  token id: each transaction's (token id, in/out) pairs per contract must be the chain's, so a line that names
  another token id fails (`differs token id: chain +#6926, export +#000000`). Neon's export of the GhostMarket
  week above: 89 lines, 38 of them NEP-11, every amount and NFT token id matches the chain
  (`tests/fixtures/neon-ghostmarket-1014-1021.csv`).
- `--json` adds a `compare` section with every difference.

### NFTs (NEP-11)

NFT transfers are rows like any other: a column per NFT contract with the number of tokens (or token fractions)
that moved, and the token id (hex, as the node reports it) on each payment. GhostMarket's exchange contract, which
holds listed NFTs in escrow, for one week of October 2024:

```
$ n3-ledger export Ndr9zZP9R2bzHN62skQMEpQufLYuGXBucV --from 2024-10-14 --to 2024-10-21 --events nft.csv
n3-ledger Ndr9zZP9R2bzHN62skQMEpQufLYuGXBucV  2024-10-14 00:00:00Z .. 2024-10-21 23:59:59Z
  blocks 6,180,745 .. 6,223,215, 34 row(s) from 38 transfer-log entries

      block  time (UTC)            txid               kind      GHOST  N3  GAS claimed  fee paid  fee payer                           counterparty
  6,182,232  2024-10-14 06:43:25Z  0xd00d31616f…57ce  transfer     +2   0            0         0  NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb  NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb
                                                                +1 GHOST NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb #a625
                                                                +1 GHOST NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb #a525
  ...
  [ok  ] fees: exact fee found for each of the transactions sent by this account (0)
  [ok  ] balance NEO: opening 0 + 0 = closing 0
  [ok  ] balance GAS: opening 121.0132742 + 0 = closing 121.0132742
  [ok  ] balance GHOST: opening 1772 + 9 = closing 1781
  [ok  ] balance N3: opening 535 - 1 = closing 534
  [skip] other tokens: not verifiable on this node (it lists 100 NFTs and NeoGo stops at 100, so there may be more)
  [ok  ] nft owners: ownerOf after block 6,223,215 for all 34 token id(s) moved: 19 received are held, 11 sent are not, 4 moved more than once: GHOST #4e26 (in, out) not held; GHOST #6126 (in, out) not held; GHOST #ff21 (in, out) not held; N3 #4f20233134323020436f6d706f736162696c697479 (out, in) held
warning: not everything could be verified on this node (see [skip] above)
$ grep 0xd00d31616f nft.csv
6182232,2024-10-14 06:43:25Z,0xd00d31616f7ef07561d79e2e0428c600e7c912ca6fdd8362f42a13fd1ae657ce,RECEIVED,NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb,Ndr9zZP9R2bzHN62skQMEpQufLYuGXBucV,1,GHOST,0,NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb,,a625
6182232,2024-10-14 06:43:25Z,0xd00d31616f7ef07561d79e2e0428c600e7c912ca6fdd8362f42a13fd1ae657ce,RECEIVED,NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb,Ndr9zZP9R2bzHN62skQMEpQufLYuGXBucV,1,GHOST,0,NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb,,a525
```

Up to 0.3.1, `n3-ledger` read only the NEP-17 transfer log, so this same week came out as 0 rows that
"reconciled": nothing in it was wrong, but the 38 NFT movements were not there. The seller of `0xd00d31616f…`
(`NM6WK4xb…`) saw that listing as a `fee-only` row, and a purchase (`0x8649b6fb…`, 2024-10-05) as 38,760 GM paid
with no NFT received.

The balance check counts tokens per contract. `nft owners` checks which ones: for every token id of an indivisible
NFT that the range moved, `ownerOf` after the last block must be this account if the token's last move was in, and
must not be if it was out. A token that left and came back counts as held, one that came and left again as not
held (above: 38 moves, 34 token ids, 4 of them moved twice; all 34 checked). So a log that names the wrong token id
fails even when the count is right.

### Kinds

| kind       | meaning                                                                                       |
|------------|-----------------------------------------------------------------------------------------------|
| `transfer` | a token moved to or from another account (sent or received; the sign tells which)              |
| `claim`    | only GAS rewards arrived, e.g. a 0-NEO transfer to yourself                                    |
| `vote`     | the account voted (NEO `Vote` event); the candidate is in `notes`                              |
| `fee-only` | the account sent a transaction that moved no token, or one that faulted (only the fee is charged) |
| `other`    | anything else, e.g. committee/validator GAS rewards minted at block level (the txid column then holds the block hash), or a token minted to you |

## Checks and exit codes

A CSV file has no place for a warning. So when a check failed or was not made, also with `--no-check`, the command line
writes a note beside each CSV file, `2025.csv.checks.txt` for `2025.csv`: `DOES NOT RECONCILE` or `UNVERIFIED`, then
every check with its result. The CSV itself keeps its name and says nothing, so send the note along when you pass the
file on. When the last day is not over yet, the note says up to when the file goes; that alone keeps the exit code at 0.
After a run that reconciles and whose last day is over there is no note; if an earlier run left one, it is rewritten
with the new result.
A difference found by `--compare` is not in it, because that is about the wallet's file.

- **fees**: the sum of this account's fee burns in each block must equal sysfee + netfee of the transactions it
  sent in that block, and every transaction it sent must have a burn.
- **balance**: for NEO, GAS and every token that moved, `balanceOf` after the block before the range plus the sum
  of all rows must equal `balanceOf` after the last block (`invokefunctionhistoric`). A missing, duplicated or
  altered amount changes that sum and fails this check, unless another error cancels it exactly. A row that
  changes no balance is not covered by it, and neither is a token that the node's transfer log never mentions (see the
  next check). A token that gives no usable symbol or decimals is `[skip]`, because its amounts can only be shown in
  smallest units. The checks are about amounts, token ids and fees. Times and counterparties are shown as the node
  gives them.

- **other tokens**: a token or NFT collection that the transfer log leaves out altogether has no row to check. So the
  node is asked what this account holds today (`getnep17balances`, `getnep11balances`). For every token there without
  a row, the block of its last transfer must not lie in the range; if that block is later, `balanceOf` before and
  after the range must be the same. Otherwise the check fails and names the contract. For a token whose last transfer
  the node does not know (block 0), `balanceOf` is also asked for an address nobody has: a contract that claims a
  balance there too invents them (two on mainnet call themselves GAS) and is named and ignored; any other is compared
  before and after the range. NeoGo lists at most 100 NFTs per account, so for an account with that many this check is
  `[skip]` and the run exits 2. What it cannot see is under [Limits](#limits).

- **nft owners**: for every token id of an indivisible NFT (0 decimals) that the range moved, including ones that
  moved more than once, `ownerOf` after the last block agrees with its last move: held if in, not held if out.
  When a token moved in and out within one block, the log does not say which came first, so that block is taken not to
  change who holds it. If it has no other move, its owner is not compared, only the number of tokens (balance check),
  and the line of this check names it. One id of a divisible NFT (or of one that gives no usable symbol or decimals)
  can have several owners, so when such an id moved, this check is `[skip]` and the run exits 2: only the total per
  contract is checked, by the balance check.

- **transfer log**: only shown when the node says it runs with `SaveInvocations`, is NeoGo 0.108 to 0.111 (which has
  that setting but does not report it), or does not say what it runs: its log may miss transfers, so every check that
  would pass is `[skip]` and the run exits 2 (1 if another check failed), also with `--no-check`.

- **range**: only shown when the node has no block in the range, or when the range is over by this computer's clock and
  the node's newest block is older than its end: later transfers are missing, so this is `[skip]` and the run exits 2,
  also with `--no-check`.

- **compare** (with `--compare FILE`): every transaction and token amount of the wallet export (NEP-17 and NEP-11,
  per contract) equals the chain, and so do the token ids and directions of its NEP-11 lines. Not done after a
  `[skip]` of **transfer log** or **range**.

Exit code 0: every check that ran passed, for the tokens listed; [Limits](#limits) names the missing transfers it can't
notice. 1: a check failed; do not use the export as it is.
2: an error, or not everything could be checked on this node (the report says what; `--no-check` skips it).

## How it works

1. Find the first and last block of the date range (UTC; `--to` includes that whole day, or that whole second if it
   has a time) by a batched search over block headers.
2. Read `getnep17transfers` and `getnep11transfers` in windows of at most 30 days and pages of 1,000 entries, the most the node returns
   at once. A node that ignores the page parameter is refused rather than silently truncated.
3. Entries whose "txhash" is the block hash are block-level: GAS burns are this account's fees, mints are block
   rewards. For each block with a burn, `getblock` lists the account's own transactions with their sysfee and
   netfee.
4. `getrawtransaction` names the sender (fee payer) of every other transaction; `getapplicationlog` of the
   account's own transactions finds votes and faulted transactions.
5. `invokefunctionhistoric balanceOf` before and after the range checks the result; `ownerOf` after the range
   checks each NFT token id that moved. `getnep17balances` and `getnep11balances` show tokens the log left out.
   `getversion` tells whether the nodes that gave the transfer log can have left some out.

## Options

```
n3-ledger export ADDRESS --from YYYY-MM-DD --to YYYY-MM-DD [--csv FILE] [--events FILE] [--json FILE] [--compare FILE]
  ADDRESS          N… address or 0x script hash
  --from, --to     UTC days (inclusive); full ISO times such as 2026-12-01T06:00:00Z also work (--to
                   includes that whole second)
  --csv FILE       one row per transaction; FILE.checks.txt is written beside it, and beside the --events file,
                   when a check failed or was not made
  --events FILE    one line per event (SENT, RECEIVED, GAS CLAIMED, GAS CREDITED, VOTE, FEE, BLOCK REWARD),
                   with the token id of each NFT line
  --json FILE      rows, events, opening/closing balances and checks
  --compare FILE   check a Neon Wallet CSV export of the same account and dates against the chain
  --rpc URL        RPC node (repeatable for failover); default: public nodes, COZ's for mainnet,
                   NSPCC's for testnet
  --network        mainnet (default) or testnet
  --no-check       skip the balance check
  -q               no progress output on stderr
```

## Requirements and limitations

Run on mainnet on 2026-12-12, same account and dates (`NiD9ny9t…`, 2026-11-24..27) on NeoGo 0.124.0
(`mainnet1.neo.coz.io`) and C# neo-cli 3.10.2 with TokensTracker (`seed1.neo.org:10332`):

| Step | RPC method | NeoGo 0.124.0 | neo-cli 3.10.2 |
|---|---|---|---|
| block range | `getblockcount`, `getblockhash`, `getblockheader` | works | works |
| transfer log | `getnep17transfers`, `getnep11transfers` (with a page number) | works | works below 1,000 entries per 30-day window; above that it ignores the page and the run stops: `the node ignores the page parameter …` (busy account `NdJbpKzs…`, 2026-12-01..02, exit 2) |
| fees | fee burns in the transfer log, `getblock` | works (`exact fee found …`) | `[FAIL] fees`: the TokensTracker log has no fee burns, so the run says so instead of exporting wrong fees (exit 1) |
| fee payer, votes, faults | `getrawtransaction`, `getapplicationlog` | works | works |
| balance check | `invokefunctionhistoric balanceOf` (and `ownerOf` for NFTs) | works (`balances reconcile`) | `[skip] … this node has no invokefunctionhistoric, which only NeoGo serves` (0.3.0 printed the node's stack trace) |

The NEP-11 steps were run on NeoGo 0.124.0 (`mainnet1.neo.coz.io`, the GhostMarket week above, 2026-12-15);
neo-cli 3.10.2 answered `getnep11transfers` for `NiD9ny9t…` (no NFTs), and has no `invokefunctionhistoric` for the
`ownerOf` check either.

neo-cli 3.11.6 (`seed1.neo.org:10332`, 2026-12-24) also refuses JSON-RPC batches of more than 10 requests. Versions up to
0.4.0 stop there with `batch refused`; since 0.4.1 the batch is sent again in the size the node names, and the run
above ends as on neo-cli 3.10.2: `[FAIL] fees`, balances `[skip]`, exit 1.

So on neo-cli the run never claims a reconciled ledger: it exits 1 or 2. `tests/fixtures/csharp-1124-1127.json`
holds the recorded neo-cli answers.

## Limits

- The node must be a NeoGo node with the NEP-17 transfer log and historic state, like the public COZ nodes
  (`mainnet1..4.neo.coz.io`). A C# node with the TokensTracker plugin does not log fee burns, so fees and
  fee-only transactions cannot be found there; the run says so and fails the fee check instead of exporting
  wrong fees. Public C# nodes also lack `invokefunctionhistoric`.
- A NeoGo node with `SaveInvocations` leaves every transfer made in a transaction out of its transfer log, ordinary
  wallet transfers included; fee burns and block rewards stay
  ([nspcc-dev/neo-go#4558](https://github.com/nspcc-dev/neo-go/issues/4558)). NeoGo 0.125.0 fixes this for new blocks
  only, and an upgrade does not fill the old gaps. NeoGo reports the setting since 0.112.0, so a run that read such a
  node's log marks nothing as checked, names a complete node and exits 2 (1 if a check failed as well).
  COZ's `testnet1`, `testnet2` and `mainnet5` ran that way on 2026-12-24, so they are not among the default nodes.
  Tested on private nodes with 0.108.0, 0.108.1, 0.109.0, 0.109.1, 0.110.0 and 0.111.0, which do not report the setting:
  with it on or off, no run exited 0. NFTs were tested on 0.110.0 only: with it on, no NFT transfer was in the log.
- A token or NFT collection that is missing from the node's transfer log altogether, for a reason `getversion` does not
  show, is noticed only if the account still holds some of it today and it either moved last inside the range or has
  another balance after the range than before. So the run can exit 0 without a word about a token that came and left
  inside the dates, or one that the account no longer holds at all. The same goes for any two missing transfers that
  cancel out in a token with rows, unless they are NFTs whose owner check notices.
- The 100 in **other tokens** is NeoGo's default. A node set to list fewer NFTs can hide some without a `[skip]`.
- A range that ends in the future, such as `--to` with today's date, is exported up to the node's newest block. The
  output gives that block's time and the run can exit 0, also when the node is behind: compare that time with the clock.
- When two tokens in one export have the same symbol, or one calls itself NEO or GAS, its symbol is followed by its
  contract hash (`GAS 0x53186a…`). Only the real NEO and GAS keep the bare name. The same goes for a symbol that is
  empty or has a space, control or non-ASCII character, which can be made to look like another one.
- A token whose symbol or decimals cannot be read (the call failed, or the contract is gone) is named by the start of
  its hash, with amounts in its smallest unit; its balance check is then `[skip]` and the run exits 2.
- NEP-17 tokens and NEP-11 NFTs. NFT token ids are given in hex as the node reports them (a collection's own
  naming, such as an integer id, is not decoded).
- A vote is recognized when this account sent the transaction. A vote signed by this account inside a
  transaction someone else sent shows as a `claim`.
- A token contract that was destroyed before the end of the range cannot be checked (`[skip]`, exit code 2).
  One deployed after the start counts as an opening balance of 0.
- Committee members get one block-reward row about every 21 blocks; a year is a long CSV.
- `n3-ledger` reports what happened on chain. It does not give prices or tax advice.

## Development

In a clone of this repository:

```
PYTHONPATH=src:tests python3 -m unittest discover -s tests -t . -v      # offline, recorded mainnet fixtures
N3_LIVE=1 PYTHONPATH=src:tests python3 -m unittest tests.test_live -v   # against public mainnet RPC
node tests/browser_check.js     # the page in a real browser against the command line; needs Playwright, see its first lines
```

In PowerShell the first one is `$env:PYTHONPATH = "src;tests"; py -m unittest discover -s tests -t .`.

The offline tests replay recorded mainnet answers, including versions altered to lose a claim or a whole token, change
an amount or drop a fee burn, which must fail. CI runs them on Linux with Python 3.10 to 3.14 and
on Windows and macOS with 3.10 and 3.14, and the live tests weekly.

## License

Apache-2.0
