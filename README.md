# Crypto Escrow Telegram Bot
 This Python bot acts as a mediator between product sellers and buyers on Telegram. It securely holds cryptocurrency in a wallet (stored in a database) and releases payment to the seller upon mutual approval from both parties.
 
Try the bot at: [Here](https://t.me/Escrow_shield_bot)

![License](https://img.shields.io/badge/license-MIT-blue) 

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)

## Features

- **Escrow Service:** Users can start escrow service and the bot will generate a wallet to receive funds for the transaction. The funds are held until both parties confirm they are satisfied with the exchange. No manual intervention is required to release or hold the funds.

- **Shop Setup:** Sellers can set up shop items with either automatic or manual key/product delivery system. Funds are automatically released to the seller upon successful delivery.

- **Broker Service:** Brokers can start a trade which will give them the agreed portion of the trade. In this process identity of seller and buyer remain anonymous to one another and only broker knows them.

- **Wallet Security:** Crypto wallets are generated and stored in a PostgreSQL database in an encrypted state. No external services are used to manage the wallets.

- **Supported Networks:**
   - Solana
   - Litecoin
   - Dogecoin
   - BSC (BEP-20)

- **Planned Networks:**

   - Tron (TRC-20)
   - TON

- **Excluded Networks:**

   - Bitcoin (due to high fees and slow transaction times)

I’m open to discussions on which networks to add and how to make this bot better and easier to use.

## Installation
Needs [Python](https://www.python.org/downloads/) 3.10 or newer (last run on 3.14)

1. Clone the repository:
   ```bash
   git clone https://github.com/glazybyte/Crypto-Escrow-Telegram-Bot.git
   ```
2. Navigate to the project directory:
   ```bash
   cd Crypto-Escrow-Telegram-Bot
   ```
3. Install dependencies:
   ```bash
   pip install --upgrade pip setuptools wheel
   pip install --only-binary :all: greenlet
   pip install -r requirements.txt
   ```

4. Install a extra library
   ```bash
   pip install solathon==1.0.7
   ```

5. edit `example.env`:

   - Get bot token from [Botfather](https://t.me/BotFather)
   
   - Get Blockcypher API key from [here](https://accounts.blockcypher.com/)
   
   **Note:** PRIVATE_KEY, SOLANA_FEE_PAYER_SECRET and BSC_FEE_PAYER_SECRET will be generated upon the first run. They are only stored in `.env` and not shown, so back up that file securely. Without PRIVATE_KEY no escrow wallet can be opened.

   ```python
   BOT_TOKEN = 'your_bot_token_from_botfather'
   BLOCK_CYPHER_API_TOKEN = '' # Free one works just fine | Will be used to push DOGE and LTC transactions
   PRIVATE_KEY = 'not_set'
   SOLANA_FEE_PAYER_SECRET = 'not_set' #used to pay tx fee for USDT on SOLANA network
   BSC_FEE_PAYER_SECRET = 'not_set' #used to pay tx fee for USDT on BSC network
   ```
   Configure database persistence with these environment variables:

   ```env
   ENABLEDB=true
   DATABASE_URL=<Render PostgreSQL Internal Database URL>
   ```

   On Render, copy the database's **Internal Database URL** from the PostgreSQL dashboard and add it as the `DATABASE_URL` environment variable on the bot service. Keep this URL private. The bot creates its required PostgreSQL tables automatically on startup; no manual SQL import is needed. Set `ENABLEDB=false` only if you intentionally want to run without persistent database storage.

6. Edit `admin.config`

   Add information about bot like: owner id, fee wallet details in this file

7. Start the bot

   Rename `example.env` to `.env` and you are good to go for starting the bot
   ```bash
   python escrowBot.py
   ```

## Owner commands

Only the `bot_owner` in `admin.config` can use these. Send `/start` to the bot from that account once, or it can't send you alerts. `/release`, `/refund` and `/closetrade` show what will happen first and only run when you repeat them with `confirm` at the end.

| Command | What it does |
|---|---|
| `/tradeinfo <id>` | Trade details, what the escrow wallet holds, and the payout state. Moderators can use it too |
| `/release <id>` | Pays the seller. Also retries a failed payout |
| `/refund <id> <address>` | Sends everything in the escrow wallet to that address, without escrow fee |
| `/closetrade <id>` | Closes a trade and frees both people. Moves no money |
| `/stuck` | Lists what the bot alerted you about and is still unsolved: failed payouts, paid trades that don't move for 3 days, shop order issues, money in closed trades |

## Internal USDT balance

Buyers can check their balance with `/balance` and pay for USDT-priced shop items with `/buy <item_id> balance`. Normal `/buy <item_id>` crypto payments are unchanged. The bot owner and configured moderators set the exact balance with `/setbalance <buyer_id> <amount_usdt>`.

Balance-paid orders do not have an escrow wallet. After the buyer confirms delivery (or the confirmation window expires), an admin must pay the seller outside the bot, then use `/settlebalance <shop_order_id> confirm` to record it. `/settlebalance <shop_order_id>` shows the amount and address first. For an order flagged for support that needs a refund, `/refundbalance <shop_order_id> confirm` restores the charged amount to the buyer's internal balance.

The bot owner and configured moderators can also use `/setescrowbalance <trade_id> <amount>` and `/clearescrowbalance <trade_id>` to set or remove a display-only override. The display labels the override and still shows the actual on-chain balance when it can be checked; overrides never affect payouts.

## Donation Section?! Damnn

Feel free to support development:

- **BTC:** bc1q2zlqujfvrauvge8t33wtm6xp4akuw5u0l9jn34

- **BSC:** 0xFB96DA72ecF2382b562219545CC8329823e119fA

- **SOL:** 54QdnQKAY1QbPZAfAn3YCnYLNuJVTgyArLvPGUB8X7Ag
