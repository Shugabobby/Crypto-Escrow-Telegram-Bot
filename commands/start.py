from telegram import Update
from telegram.ext import CallbackContext

async def execute(update: Update, context: CallbackContext, bot_state) -> None:
    user = update.effective_user
    if user:
        data = bot_state.getUser(str(user.id))
        data["username"] = user.username or ""
        data["full_name"] = user.full_name
        bot_state.setUser(str(user.id), data)
    await update.message.reply_text("Welcome! Time for a escrow? \ntype /escrow for quick pompt for escrow \n/info to know about bot")

description = "Starts the bot"
aliases = ['/start']
enabled = True
hidden = True
OperaterCommand = False
