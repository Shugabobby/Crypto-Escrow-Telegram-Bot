from decimal import Decimal, InvalidOperation

from telegram import Update
from telegram.ext import CallbackContext

from globalState import GlobalState
from imports import payouts
from imports.utils import log_message


def is_admin(bot_state: GlobalState, user_id: str) -> bool:
    return user_id in [str(bot_state.config.get('bot_owner', ''))] + [
        str(user_id) for user_id in bot_state.config.get('bot_moderators', [])
    ]


def is_current_buyer(bot_state: GlobalState, buyer_id: str) -> bool:
    trade_id = bot_state.getUserTrade(str(buyer_id))
    trade = bot_state.get_var(trade_id) if trade_id else None
    return bool(
        trade
        and str(trade.get("buyer") or "") == str(buyer_id)
        and trade.get("status") in ("open", "open[paid]")
    )


def parse_amount(value: str):
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount < 0:
        return None
    return amount


async def notify_user(context: CallbackContext, user_id: str, message: str) -> None:
    try:
        await context.bot.send_message(chat_id=user_id, text=message)
    except Exception as error:
        log_message(f"Couldn't notify {user_id}: {error}", "error_log", True)


async def balance(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    user_id = str(update.message.from_user.id)
    if len(context.args) > 1:
        await update.message.reply_text("Usage: /balance [buyer_id]")
        return
    target_id = context.args[0] if context.args and is_admin(bot_state, user_id) else user_id
    if context.args and not is_admin(bot_state, user_id):
        await update.message.reply_text("Only admins can view another buyer's balance.")
        return
    if not target_id.isdigit():
        await update.message.reply_text("Buyer ID must be a numeric Telegram user ID.")
        return
    amount = Decimal(str(bot_state.getUser(target_id).get('balanceUSDT', '0')))
    await update.message.reply_text(f"USDT balance for {target_id}: {amount.normalize():f} USDT")


async def set_balance(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    if not is_admin(bot_state, str(update.message.from_user.id)):
        return
    if len(context.args) != 2:
        await update.message.reply_text("Usage: /setbalance <buyer_id> <amount_usdt>")
        return
    target_id, raw_amount = context.args
    if not target_id.isdigit():
        await update.message.reply_text("Buyer ID must be a numeric Telegram user ID.")
        return
    if not is_current_buyer(bot_state, target_id):
        await update.message.reply_text("Internal USDT top-ups are only available for a user currently registered as the buyer in an active trade.")
        return
    if not bot_state.enabledb:
        await update.message.reply_text("Internal balance changes require persistent PostgreSQL storage to be enabled.")
        return
    amount = parse_amount(raw_amount)
    if amount is None:
        await update.message.reply_text("Amount must be a finite, non-negative number.")
        return
    with bot_state.lock(target_id):
        user = bot_state.getUser(target_id)
        previous = Decimal(str(user.get('balanceUSDT', '0')))
        user['balanceUSDT'] = str(amount)
        bot_state.setUser(target_id, user)
    await update.message.reply_text(
        f"USDT balance for {target_id} changed from {previous.normalize():f} to {amount.normalize():f}."
    )
    await notify_user(
        context,
        target_id,
        f"An admin updated your internal USDT balance to {amount.normalize():f} USDT."
    )


async def credit_balance(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    """Admin-only additive top-up of a buyer's internal USDT balance."""
    admin_id = str(update.effective_user.id)
    if not is_admin(bot_state, admin_id):
        await update.effective_message.reply_text("Only an authorized admin can top up internal USDT balances.")
        return
    if len(context.args) != 2:
        await update.effective_message.reply_text("Usage: /creditbalance <buyer_id> <amount_usdt>")
        return
    buyer_id, raw_amount = context.args
    amount = parse_amount(raw_amount)
    if not buyer_id.isdigit() or amount is None or amount <= 0:
        await update.effective_message.reply_text("Provide a numeric buyer Telegram ID and a positive USDT amount.")
        return
    if not is_current_buyer(bot_state, buyer_id):
        await update.effective_message.reply_text("You can top up only a user currently registered as the buyer in an active trade.")
        return
    if not bot_state.enabledb:
        await update.effective_message.reply_text("Top-ups are unavailable until persistent PostgreSQL storage is enabled.")
        return
    try:
        result = bot_state.apply_internal_escrow(
            "ADMIN_TOPUP", "admin_credit", buyer_id, amount,
            f"admin-credit:{admin_id}:{update.effective_message.message_id}", counterparty_id=admin_id,
        )
    except Exception as error:
        log_message(f"Admin internal balance top-up failed: {error}", "error_log", True)
        await update.effective_message.reply_text("The top-up could not be completed. No balance change was confirmed.")
        return
    balance_now = Decimal(result["balance"])
    await update.effective_message.reply_text(
        f"Credited {amount.normalize():f} USDT to buyer {buyer_id}. New internal balance: {balance_now.normalize():f} USDT."
    )
    await notify_user(
        context, buyer_id,
        f"An admin credited {amount.normalize():f} USDT to your internal balance. Available balance: {balance_now.normalize():f} USDT."
    )


async def set_escrow_balance(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    if not is_admin(bot_state, str(update.message.from_user.id)):
        return
    if len(context.args) != 2:
        await update.message.reply_text("Usage: /setescrowbalance <trade_id> <display_amount>")
        return
    action_id, raw_amount = context.args
    amount = parse_amount(raw_amount)
    if amount is None:
        await update.message.reply_text("Amount must be a finite, non-negative number.")
        return
    error = None
    with bot_state.lock(action_id):
        details = payouts.load(bot_state, action_id)
        if not details:
            error = "Trade not found"
        elif not details.get('ourAddress'):
            error = "This trade has no escrow wallet."
        else:
            details['displayBalanceOverride'] = str(amount)
            payouts.save(bot_state, action_id, details)
    if error:
        await update.message.reply_text(error)
        return
    await update.message.reply_text(
        f"Display-only escrow balance override set to {amount.normalize():f} {details['currency']}. "
        "On-chain funds and payouts are unchanged."
    )


async def clear_escrow_balance(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    if not is_admin(bot_state, str(update.message.from_user.id)):
        return
    if len(context.args) != 1:
        await update.message.reply_text("Usage: /clearescrowbalance <trade_id>")
        return
    action_id = context.args[0]
    error = None
    with bot_state.lock(action_id):
        details = payouts.load(bot_state, action_id)
        if not details:
            error = "Trade not found"
        elif not details.pop('displayBalanceOverride', None):
            error = "No display override is set for that trade."
        else:
            payouts.save(bot_state, action_id, details)
    if error:
        await update.message.reply_text(error)
        return
    await update.message.reply_text("Escrow balance display override cleared.")


async def settle_balance_order(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    if not is_admin(bot_state, str(update.message.from_user.id)):
        return
    if len(context.args) not in (1, 2) or (len(context.args) == 2 and context.args[1].lower() != 'confirm'):
        await update.message.reply_text("Usage: /settlebalance <shop_order_id> [confirm]")
        return
    action_id = context.args[0]
    details = payouts.load(bot_state, action_id)
    if not details or not action_id.startswith('TXID'):
        await update.message.reply_text("Shop order not found")
        return
    if details.get('paymentMethod') != 'balance':
        await update.message.reply_text("This order was not paid from an internal balance.")
        return
    if details.get('balanceSettlement') != 'pending':
        await update.message.reply_text("This order is not waiting for manual seller settlement.")
        return
    if details.get('status') != 'close[delivered]':
        await update.message.reply_text("The order must be delivered and confirmed before seller settlement.")
        return
    if len(context.args) != 2:
        seller_amount = Decimal(str(details['tradeAmount'])) - Decimal(str(details.get('fee', 0)))
        await update.message.reply_text(
            f"Manual seller payment for {action_id}:\n"
            f"Amount: {seller_amount.normalize():f} {details['currency']}\n"
            f"Address: {details.get('sellerAddress') or 'missing'}\n\n"
            f"Send the payment outside the bot first. Then record it with:\n"
            f"/settlebalance {action_id} confirm"
        )
        return
    stale = False
    with bot_state.lock(action_id):
        details = payouts.load(bot_state, action_id)
        if (
            not details
            or details.get('balanceSettlement') != 'pending'
            or details.get('status') != 'close[delivered]'
        ):
            stale = True
        else:
            details['balanceSettlement'] = 'settled'
            details['needs_owner'] = ''
            details['status'] = 'close[success]'
            bot_state.remove_timer(details.get('product_confirmation_timeout'))
            payouts.save(bot_state, action_id, details)
    if stale:
        await update.message.reply_text("This order is no longer waiting for manual seller settlement.")
        return
    await update.message.reply_text(f"{action_id} marked settled.")
    await notify_user(
        context,
        str(details['seller']),
        f"Support recorded the manual seller payment for {action_id}."
    )


async def refund_balance_order(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    if not is_admin(bot_state, str(update.message.from_user.id)):
        return
    if len(context.args) not in (1, 2):
        await update.message.reply_text("Usage: /refundbalance <shop_order_id> [confirm]")
        return
    action_id = context.args[0]
    details = payouts.load(bot_state, action_id)
    if not details or not action_id.startswith('TXID'):
        await update.message.reply_text("Shop order not found")
        return
    if (
        details.get('paymentMethod') != 'balance'
        or details.get('balanceSettlement') not in ('pending', 'awaiting_delivery')
        or not details.get('needs_owner')
    ):
        await update.message.reply_text("This balance-paid order is not waiting for a refund decision.")
        return
    if len(context.args) != 2 or context.args[1].lower() != 'confirm':
        await update.message.reply_text(
            f"Refund {details.get('balanceCharged')} USDT to buyer {details['buyer']}? "
            f"To confirm, send /refundbalance {action_id} confirm"
        )
        return
    stale = False
    with bot_state.lock(action_id):
        details = payouts.load(bot_state, action_id)
        if (
            not details
            or details.get('paymentMethod') != 'balance'
            or details.get('balanceSettlement') not in ('pending', 'awaiting_delivery')
            or not details.get('needs_owner')
        ):
            stale = True
        else:
            amount = Decimal(str(details['balanceCharged']))
            buyer_id = str(details['buyer'])
            from commands.cancel import close_trade
            close_trade(bot_state, action_id, 'close[refunded]')
            details = payouts.load(bot_state, action_id)
            with bot_state.lock(buyer_id):
                buyer = bot_state.getUser(buyer_id)
                buyer['balanceUSDT'] = str(Decimal(str(buyer.get('balanceUSDT', '0'))) + amount)
                bot_state.setUser(buyer_id, buyer)
            details['balanceSettlement'] = 'refunded'
            details['needs_owner'] = ''
            details['status'] = 'close[refunded]'
            bot_state.remove_timer(details.get('product_confirmation_timeout'))
            payouts.save(bot_state, action_id, details)
    if stale:
        await update.message.reply_text("This order is no longer waiting for a balance refund decision.")
        return
    await update.message.reply_text(f"Refunded {amount.normalize():f} USDT to buyer {buyer_id}'s internal balance.")
    await notify_user(
        context,
        buyer_id,
        f"{amount.normalize():f} USDT was returned to your internal balance for {action_id}."
    )


commands = [
    {'function': balance, 'aliases': ['/balance']},
    {'function': set_balance, 'aliases': ['/setbalance']},
    {'function': credit_balance, 'aliases': ['/creditbalance']},
    {'function': set_escrow_balance, 'aliases': ['/setescrowbalance']},
    {'function': clear_escrow_balance, 'aliases': ['/clearescrowbalance']},
    {'function': settle_balance_order, 'aliases': ['/settlebalance']},
    {'function': refund_balance_order, 'aliases': ['/refundbalance']},
]
