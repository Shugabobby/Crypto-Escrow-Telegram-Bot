from telegram import Update
from telegram.ext import CallbackContext
from decimal import Decimal

from globalState import GlobalState
from commands.escrow import (
    HEADER, buttons, CURRENCIES, ask_for_approval, percent
)


async def execute(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    message = update.effective_message
    user_id = str(update.effective_user.id)
    trade_id = bot_state.getUserTrade(user_id)
    trade = bot_state.get_var(trade_id) if trade_id else None

    if not trade or trade.get("status") != "open":
        await message.reply_text("You do not have an active, unpaid escrow process to go back in.")
        return
    if user_id != str(trade.get("senderId")):
        await message.reply_text("Only the person who started this escrow can move the setup back a step.")
        return
    if trade.get("paymentMethod") == "internal_balance" or Decimal(str(trade.get("internalEscrowBalance", "0") or "0")) > 0:
        await message.reply_text("This trade already has internal escrow funds. It cannot be moved backwards; contact support if a correction is needed.")
        return
    if trade.get("step7") == "done" or trade.get("ourAddress"):
        await message.reply_text(
            f"The escrow deposit address has already been issued for {trade_id}. For safety, /back is disabled now because a late blockchain payment could still arrive. Contact support if the address or terms are wrong."
        )
        return

    # Return exactly one completed setup stage, clearing only the data that
    # belongs to that stage. Trade records are saved after every rollback.
    if trade.get("step6") == "done":
        trade.update(
            step6="", step7="", step8="", sellerApproval="", buyerApproval="",
            sellerApprovalId="", buyerApprovalId="", sellerAddress="", brokerAddress=""
        )
        bot_state.set_var(trade_id, trade)
        await ask_for_approval(context.bot, bot_state, trade_id, trade)
        await message.reply_text("Moved back one step. Both parties have been asked to review and approve the trade again.")
        return

    if trade.get("step5") == "done":
        trade.update(
            step5="", sellerApproval="", buyerApproval="", sellerApprovalId="", buyerApprovalId="",
            tradeAmount="", fee=0, broker_fee=0, broker_fee_percentage=0
        )
        bot_state.set_var(trade_id, trade)
        await message.reply_text(
            HEADER + f"Moved back to the amount step. Enter the trade amount in {trade.get('currency')} again:"
        )
        return

    # Broker fee is entered after the amount but before approval. Back from
    # that prompt should return to amount entry, not all the way to currency.
    if trade.get("step4") == "done" and trade.get("tradeAmount"):
        trade.update(tradeAmount="", fee=0, broker_fee=0, broker_fee_percentage=0)
        bot_state.set_var(trade_id, trade)
        await message.reply_text(
            HEADER + f"Moved back to the amount step. Enter the trade amount in {trade.get('currency')} again:"
        )
        return

    if trade.get("step4") == "done":
        trade.update(step4="", currency="", tradeAmount="", fee=0, fee_percentage=0, broker_fee=0, broker_fee_percentage=0)
        bot_state.set_var(trade_id, trade)
        await message.reply_text(
            HEADER + "Moved back to currency selection. Choose the cryptocurrency for this trade:",
            reply_markup=buttons(trade_id, *[(currency, option) for option, currency in CURRENCIES.items()])
        )
        return

    if trade.get("step3") == "done":
        trade.update(step3="", tradeDetails="", step4="", currency="", tradeAmount="", fee=0, fee_percentage=0, broker_fee=0, broker_fee_percentage=0)
        bot_state.set_var(trade_id, trade)
        await message.reply_text(HEADER + "Moved back one step. Please describe the trade again:")
        return

    if trade.get("step2") == "done" or trade.get("seller") or trade.get("buyer"):
        # Keep the creator's selected role but clear the other party details.
        for role in ("seller", "buyer"):
            if str(trade.get(role) or "") != user_id:
                other_id = str(trade.get(role) or "")
                if other_id and bot_state.getUserTrade(other_id) == trade_id:
                    bot_state.setUserTrade(other_id, "")
                    bot_state.unlockUser(other_id)
                trade[role] = ""
                trade[f"{role}_username"] = ""
        trade.update(step2="", step3="", tradeDetails="", step4="", currency="", tradeAmount="", fee=0, fee_percentage=0, broker_fee=0, broker_fee_percentage=0)
        bot_state.set_var(trade_id, trade)
        if trade.get("brokerTrade"):
            prompt = "Moved back one step. Send the Telegram ID or @username of the Seller:"
        elif str(trade.get("seller") or "") == user_id:
            prompt = "Moved back one step. Send the Telegram ID or @username of the Buyer:"
        else:
            prompt = "Moved back one step. Send the Telegram ID or @username of the Seller:"
        await message.reply_text(HEADER + prompt)
        return

    if trade.get("step1") == "done":
        for role in ("seller", "buyer", "broker"):
            old_id = str(trade.get(role) or "")
            if old_id and old_id != user_id and bot_state.getUserTrade(old_id) == trade_id:
                bot_state.setUserTrade(old_id, "")
                bot_state.unlockUser(old_id)
            trade[role] = ""
            trade[f"{role}_username"] = ""
        trade.update(
            step1="", step2="", step3="", step4="", step5="", step6="", step7="",
            tradeDetails="", currency="", tradeAmount="", fee=0, fee_percentage=0,
            broker_fee=0, broker_fee_percentage=0, brokerTrade=False
        )
        trade["sellerApproval"] = trade["buyerApproval"] = ""
        trade["sellerApprovalId"] = trade["buyerApprovalId"] = ""
        bot_state.set_var(trade_id, trade)
        await message.reply_text(
            HEADER + "Moved back to role selection. Choose your role:",
            reply_markup=buttons(trade_id, ("Seller", "option_1"), ("Buyer", "option_2"), ("Broker", "option_25"))
        )
        return

    await message.reply_text("There is no earlier completed setup step to return to yet.")


description = "Go back one step in the current escrow setup"
aliases = ["/back"]
enabled = True
hidden = False
OperaterCommand = False
