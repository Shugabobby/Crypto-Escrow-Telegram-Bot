"""PostgreSQL persistence layer for the escrow bot.

JSON payloads remain serialized as text to preserve the existing application
data format. The schema is created automatically on startup.
"""
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
import json
import time
import copy

from imports.utils import encrypt_text, decrypt_text


class PostgresDatabase:
    def __init__(self, database_url, pool_size=5):
        if not database_url:
            raise ValueError(
                "ENABLEDB is enabled but DATABASE_URL is missing. "
                "Set DATABASE_URL to the Render PostgreSQL Internal Database URL."
            )

        url = make_url(database_url)
        if url.drivername in ("postgres", "postgresql"):
            url = url.set(drivername="postgresql+psycopg")
        elif url.drivername == "postgresql+psycopg2":
            url = url.set(drivername="postgresql+psycopg")

        self.engine = create_engine(
            url,
            pool_size=pool_size,
            max_overflow=5,
            pool_pre_ping=True,
            pool_recycle=300,
        )
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self._create_tables()

    def _create_tables(self):
        statements = [
            """CREATE TABLE IF NOT EXISTS intervals_timeouts (
                "key" VARCHAR(255) PRIMARY KEY, "value" TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS trade (
                "key" VARCHAR(255) PRIMARY KEY, "value" TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS txns (
                id VARCHAR(255) PRIMARY KEY, data TEXT NOT NULL,
                item_id VARCHAR(255), buyer VARCHAR(255)
            )""",
            """CREATE TABLE IF NOT EXISTS user_trade (
                "key" VARCHAR(255) PRIMARY KEY, "value" TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS lockmanager (
                "key" VARCHAR(255) PRIMARY KEY, "value" TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS items (
                id VARCHAR(255) PRIMARY KEY, data TEXT NOT NULL,
                seller VARCHAR(255), tags TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS wallets (
                "key" VARCHAR(255) PRIMARY KEY, "value" TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS wallet_checker_queue (
                "key" VARCHAR(255) PRIMARY KEY, "value" TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS internal_escrow_ledger (
                idempotency_key VARCHAR(255) PRIMARY KEY, data TEXT NOT NULL
            )""",
        ]
        with self.engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))

    def _execute_with_retries(self, query, params=None, max_retries=5, delay=0.9):
        last_error = None
        for attempt in range(max_retries):
            try:
                with self.engine.begin() as connection:
                    result = connection.execute(text(query), params or {})
                    # Materialize rows before the connection is returned to the pool.
                    if result.returns_rows:
                        return result.fetchall()
                    return []
            except Exception as exc:
                last_error = exc
                message = str(exc).lower()
                transient = any(term in message for term in (
                    "connection", "server closed the connection", "timeout",
                    "could not receive data", "connection reset"
                ))
                if not transient or attempt == max_retries - 1:
                    raise
                time.sleep(delay * (attempt + 1))
        raise last_error

    def send_data_lockmanager(self, key, value):
        self._send_data("lockmanager", key, value)

    def retrieve_data_lockmanager(self, key):
        return self._retrieve_data("lockmanager", key)

    def send_data_trade(self, key, value):
        self._send_data("trade", key, value)

    def retrieve_data_trade(self, key):
        return self._retrieve_data("trade", key)

    def send_data_wallets(self, key, value):
        wallet = copy.deepcopy(value)
        wallet['memonic'] = encrypt_text(wallet['memonic'])
        wallet['secretKey'] = encrypt_text(wallet['secretKey'])
        self._send_data("wallets", key, wallet)

    def retrieve_data_wallets(self, key):
        wallet = copy.deepcopy(self._retrieve_data("wallets", key))
        if not wallet:
            raise KeyError(f"No wallet saved for {key}")
        wallet['memonic'] = decrypt_text(wallet['memonic'])
        wallet['secretKey'] = decrypt_text(wallet['secretKey'])
        return wallet

    def send_data_wallet_checker_queue(self, key, value):
        self._send_data("wallet_checker_queue", key, value)

    def retrieve_data_wallet_checker_queue(self, key):
        return self._retrieve_data("wallet_checker_queue", key)

    def fetch_all_wallet_checker_queue(self):
        return self._fetch_all("wallet_checker_queue")

    def send_data_user_trade(self, key, value):
        self._send_data("user_trade", key, value)

    def find_user_by_username(self, username):
        rows = self._execute_with_retries(
            """SELECT "key" FROM user_trade
               WHERE lower(COALESCE("value"::jsonb ->> 'username', '')) = :username
               LIMIT 2""",
            {"username": username.casefold()},
        )
        return rows[0][0] if len(rows) == 1 else None

    def retrieve_data_user_trade(self, key):
        return self._retrieve_data("user_trade", key)

    def delete_wallet_checker_queue(self, key):
        self._delete_row("wallet_checker_queue", key)

    def _send_data(self, table_name, key, value):
        query = f'''INSERT INTO {table_name} ("key", "value")
                    VALUES (:key, :value)
                    ON CONFLICT ("key") DO UPDATE SET "value" = EXCLUDED."value"'''
        self._execute_with_retries(query, {"key": key, "value": json.dumps(value)})

    def _retrieve_data(self, table_name, key):
        rows = self._execute_with_retries(
            f'SELECT "value" FROM {table_name} WHERE "key" = :key', {"key": key}
        )
        return json.loads(rows[0][0]) if rows else {}

    def _fetch_all(self, table_name):
        rows = self._execute_with_retries(f'SELECT "key", "value" FROM {table_name}')
        return {row[0]: json.loads(row[1]) for row in rows} if rows else {}

    def _delete_row(self, table_name, key, col='key'):
        column = '"key"' if col == 'key' else col
        self._execute_with_retries(
            f"DELETE FROM {table_name} WHERE {column} = :key", {"key": key}
        )

    def send_data_items(self, id, value):
        value = copy.deepcopy(value)
        seller = value.pop('seller', None)
        tags = value.pop('tags', None)
        data = copy.deepcopy(value)
        data['stockList'] = [encrypt_text(item) for item in data.get('stockList', [])]
        self._send_data_with_merge("items", id, data, seller=seller, tags=tags)

    def send_data_txns(self, id, value):
        value = copy.deepcopy(value)
        item_id = value.pop('item_id', None)
        buyer = value.pop('buyer', None)
        self._send_data_with_merge("txns", id, value, item_id=item_id, buyer=buyer)

    def find_trades(self, status):
        rows = self._execute_with_retries(
            """SELECT "key" FROM trade
               WHERE (("value"::jsonb ->> 'status') = :status)""",
            {"status": status},
        )
        return [row[0] for row in rows]

    def find_paid_orders(self):
        rows = self._execute_with_retries('SELECT id, data FROM txns')
        return [
            row[0] for row in rows
            if json.loads(row[1]).get('status') in ('open[paid]', 'close[delivered]')
        ]

    def find_unfinished_payouts(self):
        query = """
            SELECT "key" FROM trade
            WHERE ("value"::jsonb ->> 'status') LIKE :status
               OR COALESCE("value"::jsonb ->> 'needs_owner', '') <> ''
            UNION ALL
            SELECT id FROM txns
            WHERE (data::jsonb ->> 'status') LIKE :status
               OR COALESCE(data::jsonb ->> 'needs_owner', '') <> ''
        """
        rows = self._execute_with_retries(query, {"status": "release[%"})
        return [row[0] for row in rows]

    def retrieve_data_items(self, id):
        item = copy.deepcopy(self._retrieve_data_with_merge("items", id))
        if not item:
            return {}
        item['stockList'] = [decrypt_text(key) for key in item.get('stockList', [])]
        return item

    def retrieve_data_txns(self, id):
        return self._retrieve_data_with_merge("txns", id)

    def fetch_items_by_seller(self, seller):
        rows = self._execute_with_retries(
            "SELECT id, data, seller, tags FROM items WHERE seller = :seller",
            {"seller": seller},
        )
        return [
            {**json.loads(row[1]), "id": row[0], "seller": row[2], "tags": row[3]}
            for row in rows
        ]

    def send_data_intervals_timeouts(self, id, type, context, cmd, next_call_at):
        self._send_data("intervals_timeouts", id, {
            "type": type, "context": context, "cmd": cmd, "next_call_at": next_call_at
        })

    def retrieve_data_intervals_timeouts(self, id):
        return self._retrieve_data("intervals_timeouts", id)

    def repair_locked_stock(self):
        """Repair interrupted orders and recalculate each item's reserved stock."""
        repaired, reserved = [], {}
        txn_rows = self._execute_with_retries(
            "SELECT id, data, item_id, buyer FROM txns"
        )
        for id, raw_data, item_id, buyer in txn_rows:
            data = json.loads(raw_data)
            if data.get('status') == 'open' and not data.get('message_id'):
                data['status'] = 'close[invoice_failed]'
                self._send_data_with_merge("txns", id, data, item_id=item_id, buyer=buyer)
                repaired.append(id)
            elif data.get('status', '').startswith('open'):
                reserved[item_id] = reserved.get(item_id, 0) + 1

        item_rows = self._execute_with_retries(
            "SELECT id, data, seller, tags FROM items"
        )
        for id, raw_data, seller, tags in item_rows:
            data = json.loads(raw_data)
            if data.get('lockedStock') != reserved.get(id, 0):
                data['lockedStock'] = reserved.get(id, 0)
                self._send_data_with_merge("items", id, data, seller=seller, tags=tags)
                repaired.append(id)
        return repaired

    def delete_item(self, id):
        self._delete_row("items", id, col='id')

    def delete_interval_timeout(self, id):
        self._delete_row("intervals_timeouts", id)

    def _send_data_with_merge(self, table_name, id, data, **additional_columns):
        columns = ["id", "data", *additional_columns.keys()]
        quoted_columns = ", ".join(f'"{column}"' for column in columns)
        placeholders = ", ".join(f":{column}" for column in columns)
        update_columns = ["data", *additional_columns.keys()]
        update_clause = ", ".join(
            f'"{column}" = EXCLUDED."{column}"' for column in update_columns
        )
        query = f"""
            INSERT INTO {table_name} ({quoted_columns})
            VALUES ({placeholders})
            ON CONFLICT (id) DO UPDATE SET {update_clause}
        """
        params = {"id": id, "data": json.dumps(data), **additional_columns}
        self._execute_with_retries(query, params)

    def _retrieve_data_with_merge(self, table_name, id):
        rows = self._execute_with_retries(
            f"SELECT * FROM {table_name} WHERE id = :id", {"id": id}
        )
        if not rows:
            return {}
        row = rows[0]._mapping
        data_json = json.loads(row["data"])
        parent_dict = {key: value for key, value in row.items() if key != "data"}
        return {**data_json, **parent_dict}

    def fetch_all_data_intervals_timeouts(self):
        return self._fetch_all("intervals_timeouts")

    def apply_internal_escrow(self, action_id, operation, user_id, amount, idempotency_key, counterparty_id=None):
        """Atomically move internal USDT between a buyer and one trade escrow account.

        Supported operations: admin_credit, fund, release, refund.
        The unique ledger key makes retries safe across bot restarts and workers.
        """
        from decimal import Decimal

        amount = Decimal(str(amount))
        if not amount.is_finite() or amount <= 0:
            raise ValueError("Amount must be a positive finite number")
        if not idempotency_key:
            raise ValueError("An idempotency key is required")

        with self.engine.begin() as connection:
            prior = connection.execute(
                text("SELECT data FROM internal_escrow_ledger WHERE idempotency_key = :key"),
                {"key": str(idempotency_key)},
            ).fetchone()
            if prior:
                entry = json.loads(prior[0])
                prior_user = connection.execute(
                    text('SELECT "value" FROM user_trade WHERE "key" = :key'),
                    {"key": str(entry["user_id"])},
                ).fetchone()
                prior_user_data = json.loads(prior_user[0]) if prior_user else {}
                prior_trade = None
                if str(action_id or "").startswith("TRADE"):
                    prior_trade_row = connection.execute(
                        text('SELECT "value" FROM trade WHERE "key" = :key'),
                        {"key": str(action_id)},
                    ).fetchone()
                    prior_trade = json.loads(prior_trade_row[0]) if prior_trade_row else None
                return {
                    "duplicate": True,
                    "entry": entry,
                    "balance": str(prior_user_data.get("balanceUSDT", "0")),
                    "trade": prior_trade,
                }

            trade = None
            if operation != "admin_credit":
                row = connection.execute(
                    text('SELECT "value" FROM trade WHERE "key" = :key FOR UPDATE'),
                    {"key": str(action_id)},
                ).fetchone()
                if not row:
                    raise ValueError("Trade not found")
                trade = json.loads(row[0])
                if str(trade.get("buyer") or "") != str(user_id) and operation == "fund":
                    raise PermissionError("Only the buyer can fund this trade")
                if operation in ("release", "refund") and str(trade.get("buyer") or "") != str(counterparty_id or user_id):
                    raise ValueError("Trade buyer mismatch")

            affected_user = str(user_id)
            connection.execute(
                text('INSERT INTO user_trade ("key", "value") VALUES (:key, :value) '
                     'ON CONFLICT ("key") DO NOTHING'),
                {"key": affected_user, "value": json.dumps({})},
            )
            user_row = connection.execute(
                text('SELECT "value" FROM user_trade WHERE "key" = :key FOR UPDATE'),
                {"key": affected_user},
            ).fetchone()
            user_data = json.loads(user_row[0]) if user_row else {}
            balance = Decimal(str(user_data.get("balanceUSDT", "0")))

            if operation == "admin_credit":
                balance += amount
            elif operation == "fund":
                if trade.get("status") != "open" or trade.get("disputed"):
                    raise ValueError("Only an unpaid, undisputed trade can be funded")
                if Decimal(str(trade.get("received", "0") or "0")) > 0:
                    raise ValueError("This trade has already received an on-chain payment; internal funding cannot be mixed with it")
                if trade.get("internalEscrowAccountId") != str(action_id):
                    raise ValueError("Create this trade's dedicated internal escrow account first")
                if trade.get("step7") != "done":
                    raise ValueError("Complete trade approval and wallet setup before funding")
                if trade.get("brokerTrade") or trade.get("currency") not in ("USDT (Solana)", "USDT (BSC Bep-20)"):
                    raise ValueError("Internal funding is only available for direct USDT trades")
                current = Decimal(str(trade.get("internalEscrowBalance", "0")))
                target = Decimal(str(trade.get("tradeAmount", "0")))
                if trade.get("paymentMethod") not in (None, "", "internal_balance"):
                    raise ValueError("This trade has already selected a different payment method")
                if target <= 0 or current + amount > target:
                    raise ValueError("Top-up would exceed the agreed trade amount")
                if balance < amount:
                    raise ValueError("Insufficient buyer internal USDT balance")
                balance -= amount
                funded_total = current + amount
                trade["internalEscrowBalance"] = str(funded_total)
                trade["paymentMethod"] = "internal_balance"
                trade["internalEscrowFunded"] = funded_total >= target
                trade["internalEscrowFundedAt"] = int(time.time())
                if funded_total >= target:
                    trade["internalEscrowStatus"] = "funded"
                    trade["status"] = "open[paid]"
                    trade["step8"] = "done"
            elif operation in ("release", "refund"):
                if not trade or trade.get("paymentMethod") != "internal_balance":
                    raise ValueError("This is not an internally funded escrow trade")
                if trade.get("internalEscrowSettled"):
                    raise ValueError("This escrow account has already been settled")
                escrow_amount = Decimal(str(trade.get("internalEscrowBalance", "0")))
                if escrow_amount < amount:
                    raise ValueError("Trade escrow balance is insufficient")
                balance += amount
                remaining = escrow_amount - amount
                if operation == "release":
                    # The amount released is the seller's net share; the remainder is the
                    # platform fee retained by the service and is not a buyer/seller balance.
                    trade["internalEscrowFeeRetained"] = str(remaining)
                    trade["internalEscrowBalance"] = "0"
                    trade["internalEscrowSettled"] = True
                    trade["internalEscrowStatus"] = "settled"
                    trade["status"] = "close[completed]"
                    trade["internalEscrowOutcome"] = operation
                    trade["internalEscrowSettledAt"] = int(time.time())
                else:
                    if remaining != 0:
                        raise ValueError("A buyer refund must return the entire remaining escrow balance")
                    trade["internalEscrowBalance"] = "0"
                    trade["internalEscrowSettled"] = True
                    trade["internalEscrowStatus"] = "settled"
                    trade["status"] = "close[refunded]"
                    trade["internalEscrowOutcome"] = operation
                    trade["internalEscrowSettledAt"] = int(time.time())
            else:
                raise ValueError("Unsupported internal escrow operation")

            user_data["balanceUSDT"] = str(balance)
            user_data["internalBalanceUpdatedAt"] = int(time.time())
            connection.execute(
                text('INSERT INTO user_trade ("key", "value") VALUES (:key, :value) '
                     'ON CONFLICT ("key") DO UPDATE SET "value" = EXCLUDED."value"'),
                {"key": affected_user, "value": json.dumps(user_data)},
            )
            if trade is not None:
                connection.execute(
                    text('UPDATE trade SET "value" = :value WHERE "key" = :key'),
                    {"key": str(action_id), "value": json.dumps(trade)},
                )

            entry = {
                "action_id": str(action_id or ""),
                "operation": operation,
                "user_id": affected_user,
                "amount": str(amount),
                "counterparty_id": str(counterparty_id or ""),
                "timestamp": int(time.time()),
                "idempotency_key": str(idempotency_key),
            }
            connection.execute(
                text("INSERT INTO internal_escrow_ledger (idempotency_key, data) "
                     "VALUES (:key, :data)"),
                {"key": str(idempotency_key), "data": json.dumps(entry)},
            )
            return {"duplicate": False, "entry": entry, "balance": str(balance),
                    "trade": trade}

    def close(self):
        self.engine.dispose()
