import asyncio
import io
import json
import os
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)


def load_config() -> dict:
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_config(config: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)


config = load_config()


def get_guild_config(guild_id: int) -> dict:
    return config.setdefault(str(guild_id), {"counter": 0})


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select(
        custom_id="ticket_open_select",
        placeholder="Seleziona",
        options=[
            discord.SelectOption(label="Crea ticket", emoji="🎫", value="open", description="Apri un nuovo ticket di assistenza"),
        ],
    )
    async def open_ticket(self, interaction: discord.Interaction, select: discord.ui.Select):
        guild = interaction.guild
        gconf = get_guild_config(guild.id)

        category_id = gconf.get("category_id")
        category = guild.get_channel(category_id) if category_id else None
        if category is None:
            await interaction.response.send_message(
                "Il sistema ticket non è configurato. Chiedi a un admin di usare /ticket-setup.", ephemeral=True
            )
            return

        existing = discord.utils.get(category.text_channels, topic=str(interaction.user.id))
        if existing:
            await interaction.response.send_message(f"Hai già un ticket aperto: {existing.mention}", ephemeral=True)
            return

        gconf["counter"] += 1
        save_config(config)
        number = gconf["counter"]

        staff_role = guild.get_role(gconf.get("staff_role_id")) if gconf.get("staff_role_id") else None

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)

        channel = await guild.create_text_channel(
            name=f"ticket-{number:04d}",
            category=category,
            overwrites=overwrites,
            topic=str(interaction.user.id),
            reason=f"Ticket aperto da {interaction.user}",
        )

        embed = discord.Embed(
            title=f"Ticket #{number:04d}",
            description=f"Ciao {interaction.user.mention}, descrivi il tuo problema. Lo staff ti risponderà appena possibile.",
            color=discord.Color.blurple(),
            timestamp=datetime.now(timezone.utc),
        )
        await channel.send(content=staff_role.mention if staff_role else None, embed=embed, view=TicketActionsView())

        await interaction.response.send_message(f"Ticket creato: {channel.mention}", ephemeral=True)


class TicketActionsView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Prendi in carico", emoji="🙋", style=discord.ButtonStyle.secondary, custom_id="ticket_claim")
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(f"🙋 {interaction.user.mention} ha preso in carico questo ticket.")

    @discord.ui.button(label="Chiudi Ticket", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="ticket_close")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Chiusura del ticket in corso, verrà archiviato tra 5 secondi...")
        await close_and_log(interaction.channel, interaction.user)


async def close_and_log(channel: discord.TextChannel, closer: discord.Member):
    guild = channel.guild
    gconf = get_guild_config(guild.id)
    log_channel_id = gconf.get("log_channel_id")
    log_channel = guild.get_channel(log_channel_id) if log_channel_id else None

    if log_channel:
        lines = []
        async for message in channel.history(limit=None, oldest_first=True):
            lines.append(f"[{message.created_at:%Y-%m-%d %H:%M}] {message.author}: {message.content}")
        transcript = "\n".join(lines) or "(nessun messaggio)"
        file = discord.File(io.BytesIO(transcript.encode("utf-8")), filename=f"{channel.name}.txt")

        opener_id = channel.topic
        opener = guild.get_member(int(opener_id)) if opener_id and opener_id.isdigit() else None

        embed = discord.Embed(
            title=f"Ticket chiuso: {channel.name}",
            color=discord.Color.red(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Aperto da", value=opener.mention if opener else "Sconosciuto")
        embed.add_field(name="Chiuso da", value=closer.mention)
        await log_channel.send(embed=embed, file=file)

    await asyncio.sleep(5)
    await channel.delete(reason=f"Ticket chiuso da {closer}")


@bot.event
async def on_ready():
    bot.add_view(TicketPanelView())
    bot.add_view(TicketActionsView())
    await bot.tree.sync()
    print(f"Bot connesso come {bot.user}")


@app_commands.default_permissions(administrator=True)
@bot.tree.command(name="ticket-setup", description="Configura il sistema ticket su questo server")
@app_commands.describe(
    canale_pannello="Canale dove pubblicare il pannello con il bottone Apri Ticket",
    categoria="Categoria dove verranno creati i canali ticket",
    ruolo_staff="Ruolo che potrà vedere e gestire i ticket",
    canale_log="Canale dove verranno inviati i transcript dei ticket chiusi",
)
async def ticket_setup(
    interaction: discord.Interaction,
    canale_pannello: discord.TextChannel,
    categoria: discord.CategoryChannel,
    ruolo_staff: discord.Role,
    canale_log: discord.TextChannel,
):
    gconf = get_guild_config(interaction.guild.id)
    gconf["category_id"] = categoria.id
    gconf["staff_role_id"] = ruolo_staff.id
    gconf["log_channel_id"] = canale_log.id
    gconf.setdefault("counter", 0)
    save_config(config)

    embed = discord.Embed(
        title="Generale",
        description="Per creare un ticket usa il menu a discesa qui sotto.",
        color=discord.Color.green(),
    )
    embed.set_footer(
        text=f"{interaction.client.user.name} - Ticketing senza clutter",
        icon_url=interaction.client.user.display_avatar.url,
    )
    await canale_pannello.send(embed=embed, view=TicketPanelView())
    await interaction.response.send_message("Sistema ticket configurato e pannello pubblicato.", ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("DISCORD_TOKEN non impostato. Copia .env.example in .env e inserisci il token.")
    bot.run(TOKEN)
