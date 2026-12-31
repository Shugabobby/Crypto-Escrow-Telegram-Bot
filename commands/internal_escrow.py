"""Per-trade internal USDT escrow accounts and their controls.

Internal funds are backed by the buyer's admin-credited balance. Every movement
is committed through the PostgreSQL ledger with an idempotency key.
"""
import time
from decimal import Decimal, InvalidOperation

from telegram import Update
from telegram.ext import CallbackContext

from globalState import GlobalState
from commands.admin_balance import is_admin
from commands.cancel import close_trade
from imports.payouts import DISPUTE_TIME, set_step_timer
from imports.utils import can_pay_to, log_message


def _amount(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and result > 0 else None


def _trade(bot_state, trade_id):
    trade_id = str(trade_id).upper()
    if not trade_id.startswith("TRADE") or len(trade_id) != 17 or not trade_id[5:].isdigit():
        return trade_id, None
    return trade_id, bot_state.get_var(trade_id)


def _party(trade, user_id):
    user_id = str(user_id)
    if user_id == str(trade.get("buyer") or ""):
        return "buyer"
    if user_id == str(trade.get("seller") or ""):
        return "seller"
    if user_id == str(trade.get("broker") or ""):
        return "broker"
    return ""


def _account_ready(trade):
    return bool(trade.get("internalEscrowAccountId") == trade.get("trade_id") or
                trade.get("internalEscrowAccountId"))


async def create_group(update: Update, context: CallbackContext, bot_state: GlobalState):
    message = update.effective_message
    if not context.args:
        await message.reply_text("Usage: /creategroup TRADE_ID")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    if not trade:
        await message.reply_text("Trade not found. Check the ID shown by /mytrade.")
        return
    if not _party(trade, update.effective_user.id):
        await message.reply_text("Only a buyer or seller in this trade can create its escrow account.")
        return
    if trade.get("status") != "open" or trade.get("disputed") or trade.get("received") or trade.get("step7") != "done":
        await message.reply_text("Finish trade approval and wallet setup first; create the internal account before any on-chain payment is received.")
        return
    if trade.get("brokerTrade"):
        await message.reply_text("Internal-balance escrow currently supports direct buyer/seller trades only, not broker trades.")
        return
    if trade.get("currency") not in ("USDT (Solana)", "USDT (BSC Bep-20)"):
        await message.reply_text("Internal escrow is denominated in USDT. This trade must use a USDT network.")
        return
    trade["trade_id"] = trade_id
    trade["internalEscrowAccountId"] = trade_id
    trade.setdefault("internalEscrowBalance", "0")
    trade.setdefault("internalEscrowLedgerVersion", 1)
    trade.setdefault("internalEscrowCreatedAt", int(time.time()))
    trade["internalEscrowStatus"] = "fundable"
    bot_state.set_var(trade_id, trade)
    await message.reply_text(
        f"Per-trade internal escrow account created for {trade_id}.\n"
        "This account is separate from every other trade and can be funded in parts from the buyer's internal USDT balance.\n\n"
        "To fund it: /fundescrow " + trade_id + " AMOUNT\n"
        "To check it: /escrowbalance " + trade_id + "\n\n"
        "Telegram group chats must be created by a participant. Add the bot as an admin, then run /linktrade " + trade_id + " inside that group."
    )


async def escrow_balance(update: Update, context: CallbackContext, bot_state: GlobalState):
    message = update.effective_message
    if len(context.args) != 1:
        await message.reply_text("Usage: /escrowbalance TRADE_ID")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    if not trade:
        await message.reply_text("Trade not found.")
        return
    if not _party(trade, update.effective_user.id) and not is_admin(bot_state, str(update.effective_user.id)):
        await message.reply_text("Only the trade parties or an admin can view this escrow account.")
        return
    internal = Decimal(str(trade.get("internalEscrowBalance", "0")))
    chain = "not created"
    chain_amount = None
    if trade.get("ourAddress"):
        from imports.wallet_utils import escrow_balance as chain_balance
        try:
            import asyncio
            chain = str(await asyncio.to_thread(chain_balance, trade["ourAddress"], trade["currency"]))
            chain_amount = Decimal(chain)
        except Exception:
            chain = "temporarily unavailable"

    available_lines = []
    if internal > 0:
        available_lines.append(f"Available internal USDT: {internal.normalize():f} USDT")
    if chain_amount is not None and chain_amount > 0:
        available_lines.append(
            f"Available on-chain balance ({trade.get('currency', 'not selected')}): {chain}"
        )

    # Show only balances that currently contain funds. If neither source has
    # funds, show both so the parties can see that the escrow is empty.
    if not available_lines:
        available_lines = [
            f"Internal USDT balance: {internal.normalize():f} USDT",
            f"On-chain balance ({trade.get('currency', 'not selected')}): {chain}",
        ]

    await message.reply_text(
        f"Escrow account: {trade_id}\n"
        + "\n".join(available_lines)
        + f"\nAccount status: {trade.get('internalEscrowStatus', 'not created')}"
    )


async def fund_escrow(update: Update, context: CallbackContext, bot_state: GlobalState):
    message = update.effective_message
    if len(context.args) != 2:
        await message.reply_text("Usage: /fundescrow TRADE_ID AMOUNT_USDT")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    amount = _amount(context.args[1])
    user_id = str(update.effective_user.id)
    if not trade or amount is None:
        await message.reply_text("Trade not found or amount is invalid. Enter a positive USDT amount.")
        return
    if str(trade.get("buyer") or "") != user_id:
        await message.reply_text("Only the buyer can fund this trade's internal escrow account.")
        return
    if not bot_state.enabledb:
        await message.reply_text("Internal escrow is disabled until persistent PostgreSQL storage is enabled.")
        return
    if not _account_ready(trade):
        await message.reply_text("Create this trade's separate escrow account first with /creategroup " + trade_id)
        return
    if (trade.get("status") != "open" or trade.get("disputed")
            or trade.get("step7") != "done"
            or Decimal(str(trade.get("received", "0") or "0")) > 0):
        await message.reply_text("Finish trade setup first. Internal funding is blocked if an on-chain payment has already been received.")
        return
    if trade.get("ourAddress"):
        try:
            import asyncio
            from imports.wallet_utils import escrow_balance as chain_balance
            onchain = await asyncio.to_thread(chain_balance, trade["ourAddress"], trade["currency"])
            if Decimal(str(onchain)) > 0:
                await message.reply_text("This trade's blockchain wallet already holds funds. Internal funding is blocked to prevent mixing payment sources. Contact support.")
                return
        except Exception as error:
            log_message(f"Could not verify chain balance before internal funding for {trade_id}: {error}", "error_log", True)
            await message.reply_text("I couldn't verify the blockchain wallet. Funding is paused for safety; please try again shortly.")
            return
    if trade.get("brokerTrade") or trade.get("currency") not in ("USDT (Solana)", "USDT (BSC Bep-20)"):
        await message.reply_text("Internal funding is available only for direct buyer/seller USDT trades.")
        return
    try:
        result = bot_state.apply_internal_escrow(
            trade_id, "fund", user_id, amount,
            f"{trade_id}:fund:{user_id}:{message.message_id}", counterparty_id=user_id,
        )
    except Exception as error:
        log_message(f"Internal escrow funding failed for {trade_id}: {error}", "error_log", True)
        await message.reply_text(f"Funding was not completed: {error}")
        return
    trade = bot_state.get_var(trade_id)
    balance_now = Decimal(str(trade.get("internalEscrowBalance", "0")))
    target = Decimal(str(trade.get("tradeAmount", "0")))
    remaining = max(Decimal("0"), target - balance_now)
    if trade.get("status") == "open[paid]":
        await message.reply_text(
            "The trade is fully funded. You may proceed with delivery."
        )
        try:
            await context.bot.send_message(
                chat_id=trade["seller"],
                text=f"{trade_id} is fully funded. You may proceed with delivery."
            )
        except Exception:
            pass
    else:
        await message.reply_text(
            f"Added {amount.normalize():f} USDT to {trade_id}.\n"
            f"Funded so far: {balance_now.normalize():f} USDT.\n"
            f"Remaining to fund: {remaining.normalize():f} USDT.\n"
            "The trade will move to paid status when the full agreed amount is funded."
        )


async def set_terms(update: Update, context: CallbackContext, bot_state: GlobalState):
    message = update.effective_message
    if len(context.args) < 2:
        await message.reply_text("Usage: /setterms TRADE_ID your agreed terms")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    terms = " ".join(context.args[1:]).strip()
    if not trade or len(terms) > 400:
        await message.reply_text("Trade not found or terms exceed 400 characters.")
        return
    if (not _party(trade, update.effective_user.id)
            or trade.get("status") != "open"
            or trade.get("step5") == "done"):
        await message.reply_text("Only a buyer or seller can set terms before both parties approve the trade.")
        return
    trade["tradeDetails"] = terms
    trade["termsUpdatedAt"] = int(time.time())
    trade["termsUpdatedBy"] = str(update.effective_user.id)
    bot_state.set_var(trade_id, trade)
    await message.reply_text(f"Terms saved for {trade_id}. Both parties should review them with /terms {trade_id}.")


async def view_terms(update: Update, context: CallbackContext, bot_state: GlobalState):
    message = update.effective_message
    if len(context.args) != 1:
        await message.reply_text("Usage: /terms TRADE_ID")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    if not trade:
        await message.reply_text("Trade not found.")
        return
    if not _party(trade, update.effective_user.id) and not is_admin(bot_state, str(update.effective_user.id)):
        await message.reply_text("Only the trade parties or an admin can view its terms.")
        return
    await message.reply_text(f"Agreed terms for {trade_id}:\n\n{trade.get('tradeDetails') or 'No terms have been recorded.'}")


async def view_rules(update: Update, context: CallbackContext, bot_state: GlobalState):
    await update.effective_message.reply_text(
        "Escrow Shield rules\n\n"
        "1. Review the trade terms and amount before funding.\n"
        "2. Every trade has its own separate escrow account; funds are not shared between trades.\n"
        "3. Internal escrow is USDT only and can be funded only by the buyer from their internal USDT balance.\n"
        "4. Only authorized admins can credit a buyer's internal balance. Buyers cannot top up their own balance.\n"
        "5. Partial funding is allowed, but the seller must not deliver until the full agreed amount is funded and the bot marks the trade paid.\n"
        "6. Never share private keys or wallet recovery phrases.\n"
        "7. Report delivery problems with /dispute before confirming delivery. Disputed funds stay locked until support resolves the case.\n"
        "8. Admin dispute resolution uses /payseller or /refundbuyer. Refunds from internal escrow return to the buyer's internal USDT balance.\n"
        ""
    )


async def add_wallet(update: Update, context: CallbackContext, bot_state: GlobalState, role: str):
    message = update.effective_message
    if len(context.args) != 2:
        await message.reply_text(f"Usage: /add{role}wallet TRADE_ID ADDRESS")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    address = context.args[1].strip()
    if not trade:
        await message.reply_text("Trade not found.")
        return
    if str(trade.get(role) or "") != str(update.effective_user.id):
        await message.reply_text(f"Only the {role} can add their wallet address.")
        return
    if trade.get("status") != "open" or Decimal(str(trade.get("internalEscrowBalance", "0"))) > 0:
        await message.reply_text("Wallet addresses can only be changed before the trade is funded.")
        return
    if not can_pay_to(address, trade.get("currency", "")):
        await message.reply_text("That address is not valid for the trade's selected currency.")
        return
    key = "sellerAddress" if role == "seller" else "buyerRefundAddress"
    trade[key] = address
    trade[key + "UpdatedAt"] = int(time.time())
    bot_state.set_var(trade_id, trade)
    await message.reply_text(f"{role.capitalize()} wallet address saved for {trade_id}.")


async def add_buyer_wallet(update: Update, context: CallbackContext, bot_state: GlobalState):
    await add_wallet(update, context, bot_state, "buyer")


async def add_seller_wallet(update: Update, context: CallbackContext, bot_state: GlobalState):
    await add_wallet(update, context, bot_state, "seller")


async def dispute(update: Update, context: CallbackContext, bot_state: GlobalState):
    message = update.effective_message
    if len(context.args) < 2:
        await message.reply_text("Usage: /dispute TRADE_ID reason")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    reason = " ".join(context.args[1:]).strip()
    user_id = str(update.effective_user.id)
    if not trade or user_id != str(trade.get("buyer") or ""):
        await message.reply_text("Only the buyer in this trade can open a dispute.")
        return
    if trade.get("status") != "open[paid]" or trade.get("step9") != "done":
        await message.reply_text("A dispute can be opened after the seller marks the item as delivered.")
        return
    if trade.get("disputed"):
        await message.reply_text("This trade already has an open dispute.")
        return
    trade["disputed"] = True
    trade["disputeReason"] = reason[:1000]
    trade["disputeOpenedBy"] = user_id
    set_step_timer(bot_state, trade_id, trade, DISPUTE_TIME)
    bot_state.set_var(trade_id, trade)
    await message.reply_text(f"Dispute opened for {trade_id}. Support will review the case.")
    for party in (trade.get("seller"), trade.get("broker")):
        if party:
            try:
                await context.bot.send_message(chat_id=party, text=f"The buyer opened a dispute for {trade_id}. Reason: {reason[:1000]}")
            except Exception:
                pass


async def _settle_internal(bot_state, trade_id, outcome, admin_id):
    trade = bot_state.get_var(trade_id)
    if not trade or trade.get("paymentMethod") != "internal_balance":
        raise ValueError("This trade is not funded from internal USDT balance")
    if trade.get("internalEscrowSettled"):
        raise ValueError("This trade's internal escrow has already been settled")
    escrow_amount = Decimal(str(trade.get("internalEscrowBalance", "0")))
    if escrow_amount <= 0:
        raise ValueError("There is no internal USDT in this trade escrow account")
    buyer_id = str(trade.get("buyer") or "")
    if outcome == "release":
        seller_id = str(trade.get("seller") or "")
        fee = Decimal(str(trade.get("fee", "0"))) + Decimal(str(trade.get("broker_fee", "0")))
        payout = escrow_amount - fee
        if payout <= 0:
            raise ValueError("The seller's net payout is not positive")
        result = bot_state.apply_internal_escrow(
            trade_id, "release", seller_id, payout,
            f"{trade_id}:release", counterparty_id=buyer_id,
        )
    else:
        result = bot_state.apply_internal_escrow(
            trade_id, "refund", buyer_id, escrow_amount,
            f"{trade_id}:refund", counterparty_id=buyer_id,
        )
    for timer in ("payment_timeout", "manual_timeout", "product_confirmation_timeout"):
        if trade.get(timer):
            bot_state.remove_timer(trade[timer])
    close_trade(bot_state, trade_id, "close[completed]" if outcome == "release" else "close[refunded]")
    return result, payout if outcome == "release" else escrow_amount


async def pay_seller(update: Update, context: CallbackContext, bot_state: GlobalState):
    message = update.effective_message
    admin_id = str(update.effective_user.id)
    if not is_admin(bot_state, admin_id):
        await message.reply_text("Only an admin can resolve a disputed escrow payout.")
        return
    if len(context.args) not in (1, 2) or (len(context.args) == 2 and context.args[1].lower() != "confirm"):
        await message.reply_text("Usage: /payseller TRADE_ID [confirm]")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    if not trade:
        await message.reply_text("Trade not found.")
        return
    if not trade.get("disputed"):
        await message.reply_text("Use this command only to resolve an open dispute.")
        return
    escrow_now = Decimal(str(trade.get("internalEscrowBalance", "0")))
    seller_net = escrow_now - Decimal(str(trade.get("fee", "0"))) - Decimal(str(trade.get("broker_fee", "0")))
    if len(context.args) == 1:
        await message.reply_text(
            f"Resolve {trade_id} in the seller's favour and credit {seller_net.normalize():f} USDT to seller {trade.get('seller')}? "
            f"Confirm with /payseller {trade_id} confirm"
        )
        return
    try:
        result, amount = await _settle_internal(bot_state, trade_id, "release", admin_id)
    except Exception as error:
        await message.reply_text(f"Seller payout was not completed: {error}")
        return
    seller_id = str(trade.get("seller"))
    await message.reply_text(f"Released {amount.normalize():f} USDT to seller {seller_id}'s internal balance for {trade_id}.")
    try:
        await context.bot.send_message(chat_id=seller_id, text=f"Support released {amount.normalize():f} USDT to your internal balance for {trade_id}.")
        await context.bot.send_message(chat_id=str(trade.get("buyer")), text=f"Support resolved {trade_id} in the seller's favour.")
    except Exception:
        pass


async def refund_buyer(update: Update, context: CallbackContext, bot_state: GlobalState):
    message = update.effective_message
    admin_id = str(update.effective_user.id)
    if not is_admin(bot_state, admin_id):
        await message.reply_text("Only an admin can authorize a disputed escrow refund.")
        return
    if len(context.args) not in (1, 2) or (len(context.args) == 2 and context.args[1].lower() != "confirm"):
        await message.reply_text("Usage: /refundbuyer TRADE_ID [confirm]")
        return
    trade_id, trade = _trade(bot_state, context.args[0])
    if not trade:
        await message.reply_text("Trade not found.")
        return
    partial_funding = (
        trade.get("status") == "open"
        and trade.get("paymentMethod") == "internal_balance"
        and Decimal(str(trade.get("internalEscrowBalance", "0"))) > 0
    )
    if not trade.get("disputed") and not partial_funding:
        await message.reply_text("This trade is not disputed and has no partially funded internal escrow to refund.")
        return
    refund_amount = Decimal(str(trade.get("internalEscrowBalance", "0")))
    if len(context.args) == 1:
        await message.reply_text(
            f"Return {refund_amount.normalize():f} USDT to buyer {trade.get('buyer')}'s internal balance? "
            f"Confirm with /refundbuyer {trade_id} confirm"
        )
        return
    try:
        result, amount = await _settle_internal(bot_state, trade_id, "refund", admin_id)
    except Exception as error:
        await message.reply_text(f"Buyer refund was not completed: {error}")
        return
    buyer_id = str(trade.get("buyer"))
    await message.reply_text(f"Returned {amount.normalize():f} USDT to buyer {buyer_id}'s internal balance for {trade_id}.")
    try:
        await context.bot.send_message(chat_id=buyer_id, text=f"Support refunded {amount.normalize():f} USDT to your internal balance for {trade_id}.")
        await context.bot.send_message(chat_id=str(trade.get("seller")), text=f"Support resolved {trade_id} with a refund to the buyer.")
    except Exception:
        pass


commands = [
    {"function": create_group, "aliases": ["/creategroup"]},
    {"function": escrow_balance, "aliases": ["/escrowbalance"]},
    {"function": fund_escrow, "aliases": ["/fundescrow"]},
    {"function": set_terms, "aliases": ["/setterms"]},
    {"function": view_terms, "aliases": ["/terms"]},
    {"function": view_rules, "aliases": ["/rules"]},
    {"function": add_buyer_wallet, "aliases": ["/addbuyerwallet"]},
    {"function": add_seller_wallet, "aliases": ["/addsellerwallet"]},
    {"function": dispute, "aliases": ["/dispute"]},
    {"function": pay_seller, "aliases": ["/payseller"]},
    {"function": refund_buyer, "aliases": ["/refundbuyer"]},
]
