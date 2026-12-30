"""Link an existing escrow trade to a Telegram group shared by its parties.

Telegram bots cannot create group chats. A buyer or seller creates the group,
adds this bot as an administrator with invite-user permission, then runs
/linktrade TRADE... inside that group. The other party receives a one-use invite
link in a private message.
"""
import time
from telegram import Update
from telegram.error import TelegramError
from telegram.ext import CallbackContext

from globalState import GlobalState


ACTIVE_STATUSES = {"open", "open[paid]"}


def _seller_id(bot_state, trade):
    seller = trade.get("seller")
    if seller:
        return str(seller)
    item_id = trade.get("item_id")
    if item_id:
        item = bot_state.get_item_details(item_id) or {}
        return str(item.get("seller") or "") or None
    return None


def _trade_parties(bot_state, trade):
    buyer = str(trade.get("buyer") or "")
    seller = _seller_id(bot_state, trade)
    return buyer, seller


def _display_name(trade, role, user_id):
    return trade.get(f"{role}_username") or f"Telegram user {user_id}"


async def execute(update: Update, context: CallbackContext, bot_state: GlobalState) -> None:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user:
        return

    if chat.type not in ("group", "supergroup"):
        await message.reply_text(
            "Run /linktrade inside the Telegram group you created for this trade. "
            "First add this bot to that group as an administrator with permission to invite users."
        )
        return

    args = context.args or []
    if len(args) != 1:
        await message.reply_text("Usage: /linktrade TRADE_ID")
        return

    trade_id = args[0].strip().upper()
    if not trade_id.startswith("TRADE") or len(trade_id) != 17 or not trade_id[5:].isdigit():
        await message.reply_text("That trade ID does not look valid. Use the exact ID shown by /mytrade.")
        return

    trade = bot_state.get_var(trade_id)
    if not trade:
        await message.reply_text("I couldn't find that trade.")
        return
    if trade.get("status") not in ACTIVE_STATUSES:
        await message.reply_text("Only an active trade can be linked to a group.")
        return

    buyer_id, seller_id = _trade_parties(bot_state, trade)
    caller_id = str(user.id)
    if caller_id not in {buyer_id, seller_id}:
        await message.reply_text("Only the buyer or seller in this trade can link its group.")
        return
    if not buyer_id or not seller_id or buyer_id == seller_id:
        await message.reply_text("This trade does not yet have both a buyer and seller. Complete the trade setup first.")
        return

    existing_group = trade.get("group_chat_id")
    if existing_group and str(existing_group) != str(chat.id):
        await message.reply_text(
            "This trade is already linked to another group. Contact support if that group is no longer usable."
        )
        return
    if existing_group and str(existing_group) == str(chat.id):
        await message.reply_text(f"This group is already linked to {trade_id}.")
        return

    try:
        bot_member = await context.bot.get_chat_member(chat.id, context.bot.id)
        if bot_member.status not in ("administrator", "creator"):
            await message.reply_text("Please make me an administrator in this group first.")
            return
        if bot_member.status == "administrator" and not getattr(bot_member, "can_invite_users", False):
            await message.reply_text("I need the administrator permission to invite users before I can link this group.")
            return

        other_id = seller_id if caller_id == buyer_id else buyer_id
        other_role = "seller" if caller_id == buyer_id else "buyer"
        other_member = await context.bot.get_chat_member(chat.id, int(other_id))
        already_in_group = other_member.status not in (
            ChatMemberStatus.LEFT, ChatMemberStatus.BANNED
        )

        invite_url = ""
        if not already_in_group:
            invite = await context.bot.create_chat_invite_link(
                chat_id=chat.id,
                name=f"{trade_id} {other_role}",
                member_limit=1,
            )
            invite_url = invite.invite_link

        # Persist the link before notifying either party. Existing trade fields are retained.
        trade["group_chat_id"] = str(chat.id)
        trade["group_title"] = chat.title or "Trade group"
        trade["group_linked_by"] = caller_id
        trade["group_linked_at"] = int(time.time())
        trade["group_invite_link"] = invite_url
        bot_state.set_var(trade_id, trade)

        if invite_url:
            try:
                await context.bot.send_message(
                    chat_id=int(other_id),
                    text=(
                        f"The {trade_id} buyer/seller has linked a Telegram group for this trade.\n\n"
                        f"Join the trade group using this one-use invite link:\n{invite_url}\n\n"
                        "The link is limited to one join. Do not forward it."
                    ),
                    disable_web_page_preview=True,
                )
            except TelegramError:
                # Revoke the invite and clear the partial link if the other party
                # has not started the bot and cannot receive private messages.
                try:
                    await context.bot.revoke_chat_invite_link(chat_id=chat.id, invite_link=invite_url)
                except TelegramError:
                    pass
                for key in ("group_chat_id", "group_title", "group_linked_by", "group_linked_at", "group_invite_link"):
                    trade.pop(key, None)
                bot_state.set_var(trade_id, trade)
                await message.reply_text(
                    "I couldn't privately message the other party, so I cancelled the invite and did not link the group. "
                    "Ask them to open this bot and send /start, then run /linktrade again."
                )
                return

        amount = trade.get("tradeAmount") or "Not set yet"
        currency = trade.get("currency") or "Not selected"
        agreement = trade.get("tradeDetails") or "Not provided yet"
        buyer_name = _display_name(trade, "buyer", buyer_id)
        seller_name = _display_name(trade, "seller", seller_id)
        summary = (
            f"🛡️ Escrow trade group linked\n\n"
            f"Trade ID: {trade_id}\n"
            f"Buyer: {buyer_name}\n"
            f"Seller: {seller_name}\n"
            f"Amount: {amount} {currency}\n"
            f"Agreement: {agreement}\n"
            f"Status: {trade.get('status')}\n\n"
            "Use /mytrade in a private chat with the bot for your personal trade controls. "
            "Never post wallet recovery phrases or private keys in this group."
        )
        await message.reply_text(summary)
    except TelegramError as exc:
        await message.reply_text(
            "I couldn't complete the group setup. Check that I'm an administrator with permission "
            "to invite users, then try again. If the problem continues, contact support."
        )
        print(f"Trade group link failed for {trade_id}: {exc}")


description = "Link a Telegram group to an active escrow trade"
aliases = ["/linktrade"]
enabled = True
hidden = False
OperaterCommand = False
