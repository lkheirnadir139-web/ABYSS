import discord
from discord.ext import commands, tasks
from discord.ui import Button, View, Select, Modal, TextInput
import asyncio
import os
import json
import re
import random
import datetime
import time
from dotenv import load_dotenv
from collections import defaultdict

load_dotenv()

# ─── CONFIG ───────────────────────────────────────────────────────────────────
TOKEN = os.getenv("DISCORD_TOKEN")
PREFIX = "!"
DATA_FILE = "data.json"

intents = discord.Intents.all()
bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None)
bot.start_time = datetime.datetime.utcnow()

# ─── DONNÉES PERSISTANTES ─────────────────────────────────────────────────────
def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r") as f:
            return json.load(f)
    return {}

def save_data(data):
    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=2)

data = load_data()

def get_guild_data(guild_id: int) -> dict:
    gid = str(guild_id)
    if gid not in data:
        data[gid] = {}
    return data[gid]

# Mémoire en RAM
warnings_db: dict = defaultdict(lambda: defaultdict(list))
muted_roles: dict = {}
snipe_cache: dict = {}
edit_snipe_cache: dict = {}
afk_users: dict = {}
reminders: list = []
giveaways: dict = {}
automod_config: dict = defaultdict(lambda: {
    "antispam": False, "antilink": False, "antiinvite": False,
    "maxmentions": 0, "badwords": []
})
ticket_config: dict = {}
reaction_roles: dict = defaultdict(dict)
spam_counter: dict = defaultdict(list)
tempbans: dict = {}
temproles: dict = {}

# ─── UTILS ────────────────────────────────────────────────────────────────────
def parse_duration(duration_str: str) -> int:
    """Convertit '1d', '2h', '30m', '60s' en secondes."""
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    match = re.match(r"(\d+)([smhdw])", duration_str.lower())
    if match:
        return int(match.group(1)) * units[match.group(2)]
    return 0

def format_duration(seconds: int) -> str:
    d, r = divmod(seconds, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    parts = []
    if d: parts.append(f"{d}j")
    if h: parts.append(f"{h}h")
    if m: parts.append(f"{m}m")
    if s: parts.append(f"{s}s")
    return " ".join(parts) if parts else "0s"

def color_from_hex(hex_str: str) -> discord.Color:
    try:
        hex_str = hex_str.lstrip("#")
        return discord.Color(int(hex_str, 16))
    except:
        return discord.Color.blurple()

def embed_success(description: str) -> discord.Embed:
    return discord.Embed(description=f"✅ {description}", color=discord.Color.green())

def embed_error(description: str) -> discord.Embed:
    return discord.Embed(description=f"❌ {description}", color=discord.Color.red())

def embed_info(title: str, description: str = "") -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.blurple())

async def log_action(guild: discord.Guild, title: str, description: str, color=discord.Color.orange()):
    gd = get_guild_data(guild.id)
    log_channel_id = gd.get("log_channel")
    if not log_channel_id:
        return
    channel = guild.get_channel(int(log_channel_id))
    if channel:
        embed = discord.Embed(title=title, description=description, color=color,
                              timestamp=datetime.datetime.utcnow())
        embed.set_footer(text=f"Serveur: {guild.name}")
        await channel.send(embed=embed)

# ─── WHITELIST ────────────────────────────────────────────────────────────────
def get_whitelist(guild_id: int) -> list:
    gd = get_guild_data(guild_id)
    return gd.setdefault("whitelist", [])

def is_whitelisted(guild_id: int, user_id: int, guild_owner_id: int) -> bool:
    """Le proprio du serveur est TOUJOURS autorisé. Sinon on vérifie la whitelist."""
    if user_id == guild_owner_id:
        return True
    return str(user_id) in get_whitelist(guild_id)

# Check global : appliqué à TOUTES les commandes
@bot.check
async def global_whitelist_check(ctx):
    if not ctx.guild:
        return False
    if is_whitelisted(ctx.guild.id, ctx.author.id, ctx.guild.owner_id):
        return True
    # Refus silencieux (pas de message pour ne pas spammer)
    return False

# ─── CHECKS ───────────────────────────────────────────────────────────────────
def is_mod():
    async def predicate(ctx):
        return (ctx.author.guild_permissions.manage_messages or
                ctx.author.guild_permissions.administrator or
                ctx.author.id == ctx.guild.owner_id)
    return commands.check(predicate)

def is_admin():
    async def predicate(ctx):
        return (ctx.author.guild_permissions.administrator or
                ctx.author.id == ctx.guild.owner_id)
    return commands.check(predicate)

# ═══════════════════════════════════════════════════════════════════════════════
#                          ÉVÉNEMENTS
# ═══════════════════════════════════════════════════════════════════════════════

@bot.event
async def on_ready():
    print(f"✅ {bot.user} est en ligne | {len(bot.guilds)} serveur(s)")

    # Suppression de TOUTES les commandes slash (globales + par serveur)
    bot.tree.clear_commands(guild=None)
    await bot.tree.sync()
    for guild in bot.guilds:
        bot.tree.clear_commands(guild=guild)
        await bot.tree.sync(guild=guild)
    print("🗑️ Toutes les commandes slash supprimées.")

    await bot.change_presence(
        activity=discord.Activity(type=discord.ActivityType.watching, name=f"{PREFIX}help | Gestion serveur")
    )
    check_tempbans.start()
    check_temproles.start()
    check_reminders.start()

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send(embed=embed_error("Tu n'as pas les permissions nécessaires."), delete_after=5)
    elif isinstance(error, commands.MemberNotFound):
        await ctx.send(embed=embed_error("Membre introuvable."), delete_after=5)
    elif isinstance(error, commands.RoleNotFound):
        await ctx.send(embed=embed_error("Rôle introuvable."), delete_after=5)
    elif isinstance(error, commands.ChannelNotFound):
        await ctx.send(embed=embed_error("Salon introuvable."), delete_after=5)
    elif isinstance(error, commands.BadArgument):
        await ctx.send(embed=embed_error(f"Argument invalide: {error}"), delete_after=5)
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(embed=embed_error(f"Argument manquant: `{error.param.name}`"), delete_after=5)
    elif isinstance(error, commands.CheckFailure):
        await ctx.send(embed=embed_error("Tu n'as pas la permission d'utiliser cette commande."), delete_after=5)
    elif isinstance(error, commands.CommandOnCooldown):
        await ctx.send(embed=embed_error(f"Cooldown ! Réessaye dans `{error.retry_after:.1f}s`"), delete_after=5)

@bot.event
async def on_message_delete(message):
    if message.author.bot:
        return
    snipe_cache[message.channel.id] = {
        "content": message.content,
        "author": str(message.author),
        "avatar": str(message.author.display_avatar.url),
        "time": datetime.datetime.utcnow().isoformat()
    }

@bot.event
async def on_message_edit(before, after):
    if before.author.bot:
        return
    edit_snipe_cache[before.channel.id] = {
        "before": before.content,
        "after": after.content,
        "author": str(before.author),
        "avatar": str(before.author.display_avatar.url),
        "time": datetime.datetime.utcnow().isoformat()
    }

@bot.event
async def on_member_join(member):
    gd = get_guild_data(member.guild.id)
    wc = gd.get("welcome_channel")
    wm = gd.get("welcome_message", "Bienvenue {mention} sur **{server}** ! 🎉")
    if wc:
        channel = member.guild.get_channel(int(wc))
        if channel:
            msg = wm.replace("{mention}", member.mention)\
                     .replace("{user}", str(member))\
                     .replace("{server}", member.guild.name)\
                     .replace("{count}", str(member.guild.member_count))
            embed = discord.Embed(description=msg, color=discord.Color.green(),
                                  timestamp=datetime.datetime.utcnow())
            embed.set_thumbnail(url=member.display_avatar.url)
            await channel.send(embed=embed)
    await log_action(member.guild, "📥 Membre rejoint", f"{member.mention} ({member})", discord.Color.green())

@bot.event
async def on_member_remove(member):
    gd = get_guild_data(member.guild.id)
    bc = gd.get("goodbye_channel")
    bm = gd.get("goodbye_message", "Au revoir **{user}** ! 😢")
    if bc:
        channel = member.guild.get_channel(int(bc))
        if channel:
            msg = bm.replace("{mention}", member.mention)\
                     .replace("{user}", str(member))\
                     .replace("{server}", member.guild.name)\
                     .replace("{count}", str(member.guild.member_count))
            embed = discord.Embed(description=msg, color=discord.Color.red(),
                                  timestamp=datetime.datetime.utcnow())
            embed.set_thumbnail(url=member.display_avatar.url)
            await channel.send(embed=embed)
    await log_action(member.guild, "📤 Membre parti", f"{member.mention} ({member})", discord.Color.red())

@bot.event
async def on_member_ban(guild, user):
    await log_action(guild, "🔨 Ban", f"{user.mention} ({user}) a été banni.", discord.Color.red())

@bot.event
async def on_member_unban(guild, user):
    await log_action(guild, "✅ Unban", f"{user} a été débanni.", discord.Color.green())

@bot.event
async def on_message(message):
    if message.author.bot or not message.guild:
        await bot.process_commands(message)
        return

    # AFK
    if message.author.id in afk_users:
        del afk_users[message.author.id]
        await message.channel.send(
            embed=embed_success(f"Bienvenue de retour {message.author.mention} ! Ton statut AFK a été retiré."),
            delete_after=5
        )

    for mentioned in message.mentions:
        if mentioned.id in afk_users:
            reason = afk_users[mentioned.id]
            await message.channel.send(
                embed=embed_info(f"💤 {mentioned.display_name} est AFK", reason),
                delete_after=10
            )

    # AUTOMOD
    am = automod_config[message.guild.id]

    # Anti-spam
    if am["antispam"]:
        now = time.time()
        uid = message.author.id
        spam_counter[uid] = [t for t in spam_counter[uid] if now - t < 5]
        spam_counter[uid].append(now)
        if len(spam_counter[uid]) >= 5:
            await message.delete()
            await message.channel.send(
                embed=embed_error(f"{message.author.mention} stop le spam !"), delete_after=5
            )
            try:
                await message.author.timeout(datetime.timedelta(minutes=5), reason="Auto-mod: spam")
            except:
                pass
            spam_counter[uid] = []
            await bot.process_commands(message)
            return

    # Anti-lien
    if am["antilink"]:
        url_pattern = re.compile(r"https?://\S+|www\.\S+")
        if url_pattern.search(message.content):
            if not message.author.guild_permissions.manage_messages:
                await message.delete()
                await message.channel.send(
                    embed=embed_error(f"{message.author.mention} les liens ne sont pas autorisés !"),
                    delete_after=5
                )
                await bot.process_commands(message)
                return

    # Anti-invite
    if am["antiinvite"]:
        invite_pattern = re.compile(r"discord\.gg/\S+|discord\.com/invite/\S+")
        if invite_pattern.search(message.content):
            if not message.author.guild_permissions.manage_guild:
                await message.delete()
                await message.channel.send(
                    embed=embed_error(f"{message.author.mention} les invitations ne sont pas autorisées !"),
                    delete_after=5
                )
                await bot.process_commands(message)
                return

    # Max mentions
    if am["maxmentions"] > 0 and len(message.mentions) > am["maxmentions"]:
        await message.delete()
        await message.channel.send(
            embed=embed_error(f"{message.author.mention} trop de mentions !"), delete_after=5
        )
        await bot.process_commands(message)
        return

    # Mots interdits
    if am["badwords"]:
        content_lower = message.content.lower()
        for word in am["badwords"]:
            if word.lower() in content_lower:
                await message.delete()
                await message.channel.send(
                    embed=embed_error(f"{message.author.mention} ce mot est interdit !"), delete_after=5
                )
                await bot.process_commands(message)
                return

    await bot.process_commands(message)

@bot.event
async def on_raw_reaction_add(payload):
    if payload.user_id == bot.user.id:
        return
    gid = str(payload.guild_id)
    mid = str(payload.message_id)
    emoji = str(payload.emoji)
    if gid in reaction_roles and mid in reaction_roles[gid]:
        role_id = reaction_roles[gid][mid].get(emoji)
        if role_id:
            guild = bot.get_guild(payload.guild_id)
            member = guild.get_member(payload.user_id)
            role = guild.get_role(int(role_id))
            if member and role:
                await member.add_roles(role, reason="Reaction role")

@bot.event
async def on_raw_reaction_remove(payload):
    gid = str(payload.guild_id)
    mid = str(payload.message_id)
    emoji = str(payload.emoji)
    if gid in reaction_roles and mid in reaction_roles[gid]:
        role_id = reaction_roles[gid][mid].get(emoji)
        if role_id:
            guild = bot.get_guild(payload.guild_id)
            member = guild.get_member(payload.user_id)
            role = guild.get_role(int(role_id))
            if member and role:
                await member.remove_roles(role, reason="Reaction role retiré")

# ═══════════════════════════════════════════════════════════════════════════════
#                          TÂCHES EN ARRIÈRE-PLAN
# ═══════════════════════════════════════════════════════════════════════════════

@tasks.loop(seconds=30)
async def check_tempbans():
    now = time.time()
    to_unban = [(uid, gid) for (uid, gid), end in list(tempbans.items()) if now >= end]
    for uid, gid in to_unban:
        guild = bot.get_guild(gid)
        if guild:
            try:
                user = await bot.fetch_user(uid)
                await guild.unban(user, reason="Tempban expiré")
            except:
                pass
        del tempbans[(uid, gid)]

@tasks.loop(seconds=30)
async def check_temproles():
    now = time.time()
    to_remove = [(uid, gid, rid) for (uid, gid, rid), end in list(temproles.items()) if now >= end]
    for uid, gid, rid in to_remove:
        guild = bot.get_guild(gid)
        if guild:
            member = guild.get_member(uid)
            role = guild.get_role(rid)
            if member and role:
                try:
                    await member.remove_roles(role, reason="Temprole expiré")
                except:
                    pass
        del temproles[(uid, gid, rid)]

@tasks.loop(seconds=10)
async def check_reminders():
    now = time.time()
    done = []
    for r in reminders:
        if now >= r["end"]:
            try:
                channel = bot.get_channel(r["channel_id"])
                if channel:
                    await channel.send(f"⏰ <@{r['user_id']}> Rappel : **{r['message']}**")
            except:
                pass
            done.append(r)
    for r in done:
        reminders.remove(r)

# ═══════════════════════════════════════════════════════════════════════════════
#                          GESTION DE LA WHITELIST
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="owner")
async def owner_add(ctx, member: discord.Member):
    """Autorise un membre à utiliser les commandes du bot. Réservé au proprio du serveur."""
    if ctx.author.id != ctx.guild.owner_id:
        return await ctx.send(embed=embed_error("Seul le **propriétaire du serveur** peut utiliser cette commande."))
    wl = get_whitelist(ctx.guild.id)
    uid = str(member.id)
    if uid in wl:
        return await ctx.send(embed=embed_error(f"**{member}** est déjà autorisé."))
    wl.append(uid)
    save_data(data)
    await ctx.send(embed=embed_success(f"✅ **{member.mention}** peut maintenant utiliser les commandes du bot."))

@bot.command(name="unowner")
async def owner_remove(ctx, member: discord.Member):
    """Retire l'autorisation d'un membre. Réservé au proprio du serveur."""
    if ctx.author.id != ctx.guild.owner_id:
        return await ctx.send(embed=embed_error("Seul le **propriétaire du serveur** peut utiliser cette commande."))
    wl = get_whitelist(ctx.guild.id)
    uid = str(member.id)
    if uid not in wl:
        return await ctx.send(embed=embed_error(f"**{member}** n'est pas dans la liste autorisée."))
    wl.remove(uid)
    save_data(data)
    await ctx.send(embed=embed_success(f"❌ **{member.mention}** ne peut plus utiliser les commandes du bot."))

@bot.command(name="whitelist", aliases=["owners"])
async def whitelist_list(ctx):
    """Affiche la liste des membres autorisés. Réservé au proprio du serveur."""
    if ctx.author.id != ctx.guild.owner_id:
        return await ctx.send(embed=embed_error("Seul le **propriétaire du serveur** peut utiliser cette commande."))
    wl = get_whitelist(ctx.guild.id)
    owner = ctx.guild.owner
    lines = [f"👑 {owner.mention} (propriétaire — toujours autorisé)"]
    for uid in wl:
        member = ctx.guild.get_member(int(uid))
        lines.append(f"✅ {member.mention if member else f'ID: {uid}'}")
    embed = embed_info(f"🔐 Membres autorisés ({len(wl) + 1})", "\n".join(lines))
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
#                          AIDE
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="help", aliases=["aide", "h"])
async def help_cmd(ctx, category: str = None):
    categories = {
        "modération": [
            "`!ban` `!unban` `!kick` `!mute` `!unmute` `!warn` `!warnings` `!clearwarns`",
            "`!softban` `!tempban` `!purge` `!purgeuser` `!nick` `!resetnick`",
            "`!deafen` `!undeafen` `!vmute` `!vunmute` `!move` `!listbans` `!listmutes`",
        ],
        "salons": [
            "`!lock` `!unlock` `!lockdown` `!unlockdown` `!slowmode` `!topic`",
            "`!clone` `!createchannel` `!deletechannel` `!rename` `!nuke`",
            "`!hide` `!unhide` `!nsfw`",
        ],
        "rôles": [
            "`!role add/remove/create/delete/info/color/hoist/mentionable`",
            "`!massrole add/remove` `!temprole`",
        ],
        "infos": [
            "`!serverinfo` `!userinfo` `!roleinfo` `!channelinfo`",
            "`!avatar` `!banner` `!botinfo` `!ping` `!uptime` `!membercount`",
            "`!boosts` `!invites` `!perms` `!id` `!joined`",
        ],
        "giveaway": [
            "`!gstart` `!gend` `!greroll` `!glist`",
        ],
        "automod": [
            "`!automod antispam/antilink/antiinvite/maxmentions/badwords`",
        ],
        "logs": [
            "`!setlog` `!logs`",
        ],
        "welcome": [
            "`!setwelcome` `!setgoodbye` `!testwelcome` `!testgoodbye`",
        ],
        "utilitaire": [
            "`!poll` `!remind` `!afk` `!snipe` `!editsnipe`",
            "`!say` `!embed` `!dm` `!announce` `!slowmode`",
            "`!steal` `!addemoji` `!delemoji` `!listroles`",
            "`!stats` `!leaderboard` `!invitebot`",
        ],
        "tickets": [
            "`!ticket setup` `!ticket close` `!ticket add` `!ticket remove`",
            "`!ticket list` `!ticket transcript` `!ticket rename`",
        ],
        "reactionroles": [
            "`!rr create` `!rr remove` `!rr list`",
        ],
    }

    if category and category.lower() in categories:
        cat = category.lower()
        embed = embed_info(f"📚 Aide — {cat.capitalize()}")
        for line in categories[cat]:
            embed.description += f"\n{line}"
        await ctx.send(embed=embed)
        return

    embed = discord.Embed(
        title="📚 Aide — Bot Gestion",
        description=f"Préfixe : `{PREFIX}` | `{PREFIX}help [catégorie]` pour les détails\n",
        color=discord.Color.blurple()
    )
    for cat, _ in categories.items():
        embed.add_field(name=f"`{PREFIX}help {cat}`", value=cat.capitalize(), inline=True)
    embed.set_footer(text=f"Bot développé pour {ctx.guild.name}")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
#                          MODÉRATION
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="ban")
@commands.has_permissions(ban_members=True)
async def ban(ctx, member: discord.Member, *, reason: str = "Aucune raison fournie"):
    if member.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        return await ctx.send(embed=embed_error("Tu ne peux pas bannir ce membre."))
    try:
        await member.send(embed=discord.Embed(
            description=f"Tu as été banni de **{ctx.guild.name}**.\nRaison : {reason}",
            color=discord.Color.red()
        ))
    except:
        pass
    await member.ban(reason=f"{ctx.author}: {reason}")
    await ctx.send(embed=embed_success(f"**{member}** a été banni. Raison : {reason}"))
    await log_action(ctx.guild, "🔨 BAN", f"Modérateur : {ctx.author.mention}\nMembre : {member.mention}\nRaison : {reason}", discord.Color.red())

@bot.command(name="unban")
@commands.has_permissions(ban_members=True)
async def unban(ctx, user_id: int, *, reason: str = "Aucune raison fournie"):
    try:
        user = await bot.fetch_user(user_id)
        await ctx.guild.unban(user, reason=f"{ctx.author}: {reason}")
        await ctx.send(embed=embed_success(f"**{user}** a été débanni. Raison : {reason}"))
        await log_action(ctx.guild, "✅ UNBAN", f"Modérateur : {ctx.author.mention}\nMembre : {user}\nRaison : {reason}", discord.Color.green())
    except discord.NotFound:
        await ctx.send(embed=embed_error("Cet utilisateur n'est pas banni ou introuvable."))

@bot.command(name="kick")
@commands.has_permissions(kick_members=True)
async def kick(ctx, member: discord.Member, *, reason: str = "Aucune raison fournie"):
    if member.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        return await ctx.send(embed=embed_error("Tu ne peux pas expulser ce membre."))
    try:
        await member.send(embed=discord.Embed(
            description=f"Tu as été expulsé de **{ctx.guild.name}**.\nRaison : {reason}",
            color=discord.Color.orange()
        ))
    except:
        pass
    await member.kick(reason=f"{ctx.author}: {reason}")
    await ctx.send(embed=embed_success(f"**{member}** a été expulsé. Raison : {reason}"))
    await log_action(ctx.guild, "👢 KICK", f"Modérateur : {ctx.author.mention}\nMembre : {member.mention}\nRaison : {reason}", discord.Color.orange())

@bot.command(name="mute", aliases=["timeout"])
@commands.has_permissions(moderate_members=True)
async def mute(ctx, member: discord.Member, duration: str = "10m", *, reason: str = "Aucune raison fournie"):
    if member.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        return await ctx.send(embed=embed_error("Tu ne peux pas muter ce membre."))
    secs = parse_duration(duration)
    if secs == 0:
        return await ctx.send(embed=embed_error("Durée invalide. Ex: `10m`, `1h`, `1d`"))
    until = datetime.datetime.utcnow() + datetime.timedelta(seconds=secs)
    await member.timeout(datetime.timedelta(seconds=secs), reason=f"{ctx.author}: {reason}")
    await ctx.send(embed=embed_success(f"**{member}** est muté pour **{format_duration(secs)}**. Raison : {reason}"))
    await log_action(ctx.guild, "🔇 MUTE", f"Modérateur : {ctx.author.mention}\nMembre : {member.mention}\nDurée : {format_duration(secs)}\nRaison : {reason}", discord.Color.orange())

@bot.command(name="unmute", aliases=["untimeout"])
@commands.has_permissions(moderate_members=True)
async def unmute(ctx, member: discord.Member, *, reason: str = "Aucune raison fournie"):
    await member.timeout(None, reason=f"{ctx.author}: {reason}")
    await ctx.send(embed=embed_success(f"**{member}** a été unmuté."))
    await log_action(ctx.guild, "🔊 UNMUTE", f"Modérateur : {ctx.author.mention}\nMembre : {member.mention}\nRaison : {reason}", discord.Color.green())

@bot.command(name="softban")
@commands.has_permissions(ban_members=True)
async def softban(ctx, member: discord.Member, *, reason: str = "Aucune raison fournie"):
    await member.ban(reason=f"Softban par {ctx.author}: {reason}", delete_message_days=7)
    await ctx.guild.unban(member, reason="Softban — unban automatique")
    await ctx.send(embed=embed_success(f"**{member}** a été softbanni (messages supprimés, réinvitation possible)."))
    await log_action(ctx.guild, "🔨 SOFTBAN", f"Modérateur : {ctx.author.mention}\nMembre : {member.mention}\nRaison : {reason}", discord.Color.orange())

@bot.command(name="tempban")
@commands.has_permissions(ban_members=True)
async def tempban(ctx, member: discord.Member, duration: str = "1d", *, reason: str = "Aucune raison fournie"):
    secs = parse_duration(duration)
    if secs == 0:
        return await ctx.send(embed=embed_error("Durée invalide. Ex: `1d`, `12h`"))
    try:
        await member.send(embed=discord.Embed(
            description=f"Tu as été banni temporairement de **{ctx.guild.name}** pour **{format_duration(secs)}**.\nRaison : {reason}",
            color=discord.Color.red()
        ))
    except:
        pass
    await member.ban(reason=f"Tempban par {ctx.author}: {reason}")
    tempbans[(member.id, ctx.guild.id)] = time.time() + secs
    await ctx.send(embed=embed_success(f"**{member}** banni pour **{format_duration(secs)}**."))
    await log_action(ctx.guild, "⏳ TEMPBAN", f"Modérateur : {ctx.author.mention}\nMembre : {member.mention}\nDurée : {format_duration(secs)}\nRaison : {reason}", discord.Color.red())

@bot.command(name="warn")
@is_mod()
async def warn(ctx, member: discord.Member, *, reason: str = "Aucune raison fournie"):
    warnings_db[ctx.guild.id][member.id].append({
        "reason": reason,
        "mod": str(ctx.author),
        "time": datetime.datetime.utcnow().isoformat()
    })
    count = len(warnings_db[ctx.guild.id][member.id])
    try:
        await member.send(embed=discord.Embed(
            description=f"Tu as reçu un avertissement sur **{ctx.guild.name}** ({count} au total).\nRaison : {reason}",
            color=discord.Color.yellow()
        ))
    except:
        pass
    await ctx.send(embed=embed_success(f"**{member}** averti. Total : **{count}** avertissement(s). Raison : {reason}"))
    await log_action(ctx.guild, "⚠️ WARN", f"Modérateur : {ctx.author.mention}\nMembre : {member.mention}\nAvertissement #{count}\nRaison : {reason}", discord.Color.yellow())

@bot.command(name="warnings", aliases=["warns"])
@is_mod()
async def warnings_cmd(ctx, member: discord.Member):
    w = warnings_db[ctx.guild.id][member.id]
    if not w:
        return await ctx.send(embed=embed_info(f"Avertissements de {member}", "Aucun avertissement."))
    embed = embed_info(f"⚠️ Avertissements de {member} ({len(w)})")
    for i, warn in enumerate(w, 1):
        embed.description += f"\n**#{i}** — {warn['reason']} (par {warn['mod']})"
    await ctx.send(embed=embed)

@bot.command(name="clearwarns", aliases=["clearwarnings"])
@is_mod()
async def clearwarns(ctx, member: discord.Member):
    warnings_db[ctx.guild.id][member.id] = []
    await ctx.send(embed=embed_success(f"Avertissements de **{member}** effacés."))

@bot.command(name="delwarn")
@is_mod()
async def delwarn(ctx, member: discord.Member, index: int):
    w = warnings_db[ctx.guild.id][member.id]
    if index < 1 or index > len(w):
        return await ctx.send(embed=embed_error("Numéro d'avertissement invalide."))
    w.pop(index - 1)
    await ctx.send(embed=embed_success(f"Avertissement #{index} de **{member}** supprimé."))

@bot.command(name="purge", aliases=["clear"])
@commands.has_permissions(manage_messages=True)
async def purge(ctx, amount: int = 10):
    if amount < 1 or amount > 1000:
        return await ctx.send(embed=embed_error("Entrez un nombre entre 1 et 1000."))
    await ctx.message.delete()
    deleted = await ctx.channel.purge(limit=amount)
    msg = await ctx.send(embed=embed_success(f"**{len(deleted)}** message(s) supprimé(s)."))
    await msg.delete(delay=3)
    await log_action(ctx.guild, "🗑️ PURGE", f"Modérateur : {ctx.author.mention}\nSalon : {ctx.channel.mention}\nMessages supprimés : {len(deleted)}")

@bot.command(name="purgeuser")
@commands.has_permissions(manage_messages=True)
async def purgeuser(ctx, member: discord.Member, amount: int = 50):
    await ctx.message.delete()
    deleted = await ctx.channel.purge(limit=amount, check=lambda m: m.author == member)
    msg = await ctx.send(embed=embed_success(f"**{len(deleted)}** message(s) de **{member}** supprimé(s)."))
    await msg.delete(delay=3)

@bot.command(name="purgebot")
@commands.has_permissions(manage_messages=True)
async def purgebot(ctx, amount: int = 50):
    await ctx.message.delete()
    deleted = await ctx.channel.purge(limit=amount, check=lambda m: m.author.bot)
    msg = await ctx.send(embed=embed_success(f"**{len(deleted)}** message(s) de bots supprimé(s)."))
    await msg.delete(delay=3)

@bot.command(name="purgecontains")
@commands.has_permissions(manage_messages=True)
async def purgecontains(ctx, *, text: str):
    await ctx.message.delete()
    deleted = await ctx.channel.purge(limit=200, check=lambda m: text.lower() in m.content.lower())
    msg = await ctx.send(embed=embed_success(f"**{len(deleted)}** message(s) contenant `{text}` supprimé(s)."))
    await msg.delete(delay=3)

@bot.command(name="nick")
@commands.has_permissions(manage_nicknames=True)
async def nick(ctx, member: discord.Member, *, nickname: str):
    await member.edit(nick=nickname)
    await ctx.send(embed=embed_success(f"Pseudo de **{member}** changé en **{nickname}**."))

@bot.command(name="resetnick")
@commands.has_permissions(manage_nicknames=True)
async def resetnick(ctx, member: discord.Member):
    await member.edit(nick=None)
    await ctx.send(embed=embed_success(f"Pseudo de **{member}** réinitialisé."))

@bot.command(name="deafen")
@commands.has_permissions(deafen_members=True)
async def deafen(ctx, member: discord.Member, *, reason: str = "Aucune raison"):
    await member.edit(deafen=True, reason=reason)
    await ctx.send(embed=embed_success(f"**{member}** a été sourdine (vocal)."))

@bot.command(name="undeafen")
@commands.has_permissions(deafen_members=True)
async def undeafen(ctx, member: discord.Member, *, reason: str = "Aucune raison"):
    await member.edit(deafen=False, reason=reason)
    await ctx.send(embed=embed_success(f"**{member}** n'est plus sourdine (vocal)."))

@bot.command(name="vmute")
@commands.has_permissions(mute_members=True)
async def vmute(ctx, member: discord.Member, *, reason: str = "Aucune raison"):
    await member.edit(mute=True, reason=reason)
    await ctx.send(embed=embed_success(f"**{member}** a été muté en vocal."))

@bot.command(name="vunmute")
@commands.has_permissions(mute_members=True)
async def vunmute(ctx, member: discord.Member, *, reason: str = "Aucune raison"):
    await member.edit(mute=False, reason=reason)
    await ctx.send(embed=embed_success(f"**{member}** a été unmuté en vocal."))

@bot.command(name="move")
@commands.has_permissions(move_members=True)
async def move(ctx, member: discord.Member, channel: discord.VoiceChannel):
    await member.move_to(channel)
    await ctx.send(embed=embed_success(f"**{member}** déplacé vers **{channel.name}**."))

@bot.command(name="disconnect", aliases=["dc"])
@commands.has_permissions(move_members=True)
async def disconnect(ctx, member: discord.Member):
    await member.move_to(None)
    await ctx.send(embed=embed_success(f"**{member}** a été déconnecté du vocal."))

@bot.command(name="listbans")
@commands.has_permissions(ban_members=True)
async def listbans(ctx):
    bans = [entry async for entry in ctx.guild.bans()]
    if not bans:
        return await ctx.send(embed=embed_info("Liste des bans", "Aucun membre banni."))
    text = "\n".join([f"• {entry.user} (`{entry.user.id}`)" for entry in bans[:30]])
    if len(bans) > 30:
        text += f"\n... et {len(bans) - 30} de plus."
    embed = embed_info(f"🔨 Bannis ({len(bans)})", text)
    await ctx.send(embed=embed)

@bot.command(name="listmutes")
@is_mod()
async def listmutes(ctx):
    muted = [m for m in ctx.guild.members if m.is_timed_out()]
    if not muted:
        return await ctx.send(embed=embed_info("Liste des mutés", "Aucun membre muté."))
    text = "\n".join([f"• {m.mention} — jusqu'au <t:{int(m.timed_out_until.timestamp())}:R>" for m in muted[:30]])
    await ctx.send(embed=embed_info(f"🔇 Mutés ({len(muted)})", text))

# ═══════════════════════════════════════════════════════════════════════════════
#                          GESTION DES SALONS
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="lock")
@commands.has_permissions(manage_channels=True)
async def lock(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.send_messages = False
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
    await channel.send(embed=embed_success(f"🔒 Salon **{channel.name}** verrouillé par {ctx.author.mention}."))
    if channel != ctx.channel:
        await ctx.send(embed=embed_success(f"Salon **{channel.name}** verrouillé."))
    await log_action(ctx.guild, "🔒 LOCK", f"Modérateur : {ctx.author.mention}\nSalon : {channel.mention}")

@bot.command(name="unlock")
@commands.has_permissions(manage_channels=True)
async def unlock(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.send_messages = None
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
    await channel.send(embed=embed_success(f"🔓 Salon **{channel.name}** déverrouillé par {ctx.author.mention}."))
    if channel != ctx.channel:
        await ctx.send(embed=embed_success(f"Salon **{channel.name}** déverrouillé."))
    await log_action(ctx.guild, "🔓 UNLOCK", f"Modérateur : {ctx.author.mention}\nSalon : {channel.mention}")

@bot.command(name="lockdown")
@commands.has_permissions(administrator=True)
async def lockdown(ctx):
    locked = []
    for channel in ctx.guild.text_channels:
        overwrite = channel.overwrites_for(ctx.guild.default_role)
        overwrite.send_messages = False
        try:
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
            locked.append(channel.name)
        except:
            pass
    await ctx.send(embed=embed_success(f"🔒 **Lockdown activé** — {len(locked)} salons verrouillés."))
    await log_action(ctx.guild, "🔒 LOCKDOWN", f"Activé par : {ctx.author.mention}", discord.Color.red())

@bot.command(name="unlockdown")
@commands.has_permissions(administrator=True)
async def unlockdown(ctx):
    unlocked = []
    for channel in ctx.guild.text_channels:
        overwrite = channel.overwrites_for(ctx.guild.default_role)
        overwrite.send_messages = None
        try:
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
            unlocked.append(channel.name)
        except:
            pass
    await ctx.send(embed=embed_success(f"🔓 **Lockdown désactivé** — {len(unlocked)} salons déverrouillés."))
    await log_action(ctx.guild, "🔓 UNLOCKDOWN", f"Désactivé par : {ctx.author.mention}", discord.Color.green())

@bot.command(name="slowmode")
@commands.has_permissions(manage_channels=True)
async def slowmode(ctx, seconds: int = 0, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    if seconds < 0 or seconds > 21600:
        return await ctx.send(embed=embed_error("Valeur entre 0 et 21600 secondes."))
    await channel.edit(slowmode_delay=seconds)
    if seconds == 0:
        await ctx.send(embed=embed_success(f"Slowmode désactivé dans {channel.mention}."))
    else:
        await ctx.send(embed=embed_success(f"Slowmode de **{seconds}s** dans {channel.mention}."))

@bot.command(name="topic")
@commands.has_permissions(manage_channels=True)
async def topic(ctx, channel: discord.TextChannel = None, *, topic: str = ""):
    channel = channel or ctx.channel
    await channel.edit(topic=topic)
    await ctx.send(embed=embed_success(f"Sujet de {channel.mention} mis à jour."))

@bot.command(name="clone")
@commands.has_permissions(manage_channels=True)
async def clone(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    new_ch = await channel.clone(name=channel.name + "-clone")
    await ctx.send(embed=embed_success(f"Salon {channel.mention} cloné en {new_ch.mention}."))

@bot.command(name="createchannel", aliases=["cc"])
@commands.has_permissions(manage_channels=True)
async def createchannel(ctx, channel_type: str = "text", *, name: str = "nouveau-salon"):
    name = name.replace(" ", "-").lower()
    if channel_type in ["text", "texte", "t"]:
        ch = await ctx.guild.create_text_channel(name)
        await ctx.send(embed=embed_success(f"Salon texte {ch.mention} créé."))
    elif channel_type in ["voice", "vocal", "v"]:
        ch = await ctx.guild.create_voice_channel(name)
        await ctx.send(embed=embed_success(f"Salon vocal **{ch.name}** créé."))
    elif channel_type in ["category", "catégorie", "c"]:
        ch = await ctx.guild.create_category(name)
        await ctx.send(embed=embed_success(f"Catégorie **{ch.name}** créée."))
    else:
        await ctx.send(embed=embed_error("Type : `text`, `voice`, `category`"))

@bot.command(name="deletechannel", aliases=["dc2"])
@commands.has_permissions(manage_channels=True)
async def deletechannel(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    name = channel.name
    await channel.delete()
    if channel != ctx.channel:
        await ctx.send(embed=embed_success(f"Salon **#{name}** supprimé."))

@bot.command(name="rename")
@commands.has_permissions(manage_channels=True)
async def rename(ctx, channel: discord.TextChannel = None, *, name: str = ""):
    if not name:
        return await ctx.send(embed=embed_error("Fournis un nouveau nom."))
    channel = channel or ctx.channel
    old_name = channel.name
    await channel.edit(name=name.replace(" ", "-").lower())
    await ctx.send(embed=embed_success(f"**#{old_name}** renommé en **{channel.mention}**."))

@bot.command(name="nuke")
@commands.has_permissions(administrator=True)
async def nuke(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    pos = channel.position
    category = channel.category
    overwrites = channel.overwrites
    name = channel.name
    topic = channel.topic
    await channel.delete()
    new_ch = await ctx.guild.create_text_channel(
        name, category=category, position=pos,
        overwrites=overwrites, topic=topic
    )
    await new_ch.send(embed=embed_success(f"💥 Salon nuké par {ctx.author.mention}."))
    await log_action(ctx.guild, "💥 NUKE", f"Modérateur : {ctx.author.mention}\nSalon : #{name}", discord.Color.red())

@bot.command(name="hide")
@commands.has_permissions(manage_channels=True)
async def hide(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    await channel.set_permissions(ctx.guild.default_role, view_channel=False)
    await ctx.send(embed=embed_success(f"Salon {channel.mention} caché."))

@bot.command(name="unhide")
@commands.has_permissions(manage_channels=True)
async def unhide(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    await channel.set_permissions(ctx.guild.default_role, view_channel=True)
    await ctx.send(embed=embed_success(f"Salon {channel.mention} rendu visible."))

@bot.command(name="nsfw")
@commands.has_permissions(manage_channels=True)
async def nsfw(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    await channel.edit(nsfw=not channel.is_nsfw())
    status = "activé" if channel.is_nsfw() else "désactivé"
    await ctx.send(embed=embed_success(f"NSFW **{status}** dans {channel.mention}."))

# ═══════════════════════════════════════════════════════════════════════════════
#                          GESTION DES RÔLES
# ═══════════════════════════════════════════════════════════════════════════════

@bot.group(name="role", invoke_without_command=True)
@commands.has_permissions(manage_roles=True)
async def role_group(ctx):
    await ctx.send(embed=embed_info("Commandes de rôles", "`!role add/remove/create/delete/info/color/hoist/mentionable`"))

@role_group.command(name="add")
@commands.has_permissions(manage_roles=True)
async def role_add(ctx, member: discord.Member, role: discord.Role):
    if role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        return await ctx.send(embed=embed_error("Tu ne peux pas donner ce rôle."))
    await member.add_roles(role)
    await ctx.send(embed=embed_success(f"Rôle {role.mention} ajouté à **{member}**."))

@role_group.command(name="remove")
@commands.has_permissions(manage_roles=True)
async def role_remove(ctx, member: discord.Member, role: discord.Role):
    if role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        return await ctx.send(embed=embed_error("Tu ne peux pas retirer ce rôle."))
    await member.remove_roles(role)
    await ctx.send(embed=embed_success(f"Rôle {role.mention} retiré de **{member}**."))

@role_group.command(name="create")
@commands.has_permissions(manage_roles=True)
async def role_create(ctx, name: str, color: str = "000000"):
    role = await ctx.guild.create_role(name=name, color=color_from_hex(color))
    await ctx.send(embed=embed_success(f"Rôle {role.mention} créé."))

@role_group.command(name="delete")
@commands.has_permissions(manage_roles=True)
async def role_delete(ctx, role: discord.Role):
    if role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        return await ctx.send(embed=embed_error("Tu ne peux pas supprimer ce rôle."))
    name = role.name
    await role.delete()
    await ctx.send(embed=embed_success(f"Rôle **{name}** supprimé."))

@role_group.command(name="info")
async def role_info(ctx, role: discord.Role):
    embed = embed_info(f"Info — {role.name}")
    embed.color = role.color
    embed.add_field(name="ID", value=str(role.id))
    embed.add_field(name="Couleur", value=str(role.color))
    embed.add_field(name="Membres", value=str(len(role.members)))
    embed.add_field(name="Hoist", value="✅" if role.hoist else "❌")
    embed.add_field(name="Mentionnable", value="✅" if role.mentionable else "❌")
    embed.add_field(name="Position", value=str(role.position))
    embed.add_field(name="Créé le", value=role.created_at.strftime("%d/%m/%Y"))
    await ctx.send(embed=embed)

@role_group.command(name="color", aliases=["colour"])
@commands.has_permissions(manage_roles=True)
async def role_color(ctx, role: discord.Role, color: str):
    await role.edit(color=color_from_hex(color))
    await ctx.send(embed=embed_success(f"Couleur du rôle {role.mention} changée."))

@role_group.command(name="hoist")
@commands.has_permissions(manage_roles=True)
async def role_hoist(ctx, role: discord.Role):
    await role.edit(hoist=not role.hoist)
    status = "activé" if role.hoist else "désactivé"
    await ctx.send(embed=embed_success(f"Hoist **{status}** pour {role.mention}."))

@role_group.command(name="mentionable")
@commands.has_permissions(manage_roles=True)
async def role_mentionable(ctx, role: discord.Role):
    await role.edit(mentionable=not role.mentionable)
    status = "activé" if role.mentionable else "désactivé"
    await ctx.send(embed=embed_success(f"Mentionnable **{status}** pour {role.mention}."))

@role_group.command(name="rename")
@commands.has_permissions(manage_roles=True)
async def role_rename(ctx, role: discord.Role, *, name: str):
    old = role.name
    await role.edit(name=name)
    await ctx.send(embed=embed_success(f"Rôle **{old}** renommé en **{name}**."))

@bot.command(name="massrole")
@commands.has_permissions(manage_roles=True)
async def massrole(ctx, action: str, role: discord.Role):
    if action not in ["add", "remove"]:
        return await ctx.send(embed=embed_error("Action : `add` ou `remove`"))
    msg = await ctx.send(embed=embed_info("Massrole en cours...", "Patience..."))
    count = 0
    for member in ctx.guild.members:
        try:
            if action == "add" and role not in member.roles:
                await member.add_roles(role)
                count += 1
            elif action == "remove" and role in member.roles:
                await member.remove_roles(role)
                count += 1
        except:
            pass
    await msg.edit(embed=embed_success(f"Rôle {role.mention} {'ajouté à' if action == 'add' else 'retiré de'} **{count}** membres."))

@bot.command(name="temprole")
@commands.has_permissions(manage_roles=True)
async def temprole(ctx, member: discord.Member, role: discord.Role, duration: str = "1h"):
    secs = parse_duration(duration)
    if secs == 0:
        return await ctx.send(embed=embed_error("Durée invalide."))
    await member.add_roles(role)
    temproles[(member.id, ctx.guild.id, role.id)] = time.time() + secs
    await ctx.send(embed=embed_success(f"Rôle {role.mention} donné à **{member}** pour **{format_duration(secs)}**."))

@bot.command(name="listroles")
async def listroles(ctx):
    roles = [r for r in reversed(ctx.guild.roles) if r.name != "@everyone"]
    text = " ".join([r.mention for r in roles[:30]])
    if len(roles) > 30:
        text += f"\n... et {len(roles) - 30} de plus."
    embed = embed_info(f"Rôles du serveur ({len(roles)})", text)
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
#                          INFORMATIONS
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="serverinfo", aliases=["si"])
async def serverinfo(ctx):
    guild = ctx.guild
    embed = discord.Embed(title=f"📊 {guild.name}", color=discord.Color.blurple(),
                          timestamp=datetime.datetime.utcnow())
    embed.set_thumbnail(url=guild.icon.url if guild.icon else discord.Embed.Empty)
    embed.add_field(name="ID", value=str(guild.id))
    embed.add_field(name="Propriétaire", value=str(guild.owner))
    embed.add_field(name="Membres", value=f"{guild.member_count} total\n{sum(1 for m in guild.members if not m.bot)} humains\n{sum(1 for m in guild.members if m.bot)} bots")
    embed.add_field(name="Salons", value=f"💬 {len(guild.text_channels)} texte\n🔊 {len(guild.voice_channels)} vocal\n📁 {len(guild.categories)} catégories")
    embed.add_field(name="Rôles", value=str(len(guild.roles)))
    embed.add_field(name="Emojis", value=str(len(guild.emojis)))
    embed.add_field(name="Boosts", value=f"Niveau {guild.premium_tier} ({guild.premium_subscription_count} boosts)")
    embed.add_field(name="Créé le", value=guild.created_at.strftime("%d/%m/%Y à %H:%M"))
    embed.add_field(name="Région", value=str(guild.preferred_locale))
    embed.add_field(name="Vérification", value=str(guild.verification_level).capitalize())
    await ctx.send(embed=embed)

@bot.command(name="userinfo", aliases=["ui", "whois"])
async def userinfo(ctx, member: discord.Member = None):
    member = member or ctx.author
    roles = [r.mention for r in member.roles if r.name != "@everyone"]
    embed = discord.Embed(title=f"👤 {member}", color=member.color,
                          timestamp=datetime.datetime.utcnow())
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="ID", value=str(member.id))
    embed.add_field(name="Pseudo", value=member.display_name)
    embed.add_field(name="Compte créé", value=member.created_at.strftime("%d/%m/%Y"))
    embed.add_field(name="A rejoint", value=member.joined_at.strftime("%d/%m/%Y") if member.joined_at else "Inconnu")
    embed.add_field(name="Bot", value="✅" if member.bot else "❌")
    embed.add_field(name="En timeout", value="✅" if member.is_timed_out() else "❌")
    embed.add_field(name=f"Rôles ({len(roles)})", value=" ".join(roles[:10]) or "Aucun", inline=False)
    warns = len(warnings_db[ctx.guild.id][member.id])
    embed.add_field(name="Avertissements", value=str(warns))
    await ctx.send(embed=embed)

@bot.command(name="avatar", aliases=["av", "pfp"])
async def avatar(ctx, member: discord.Member = None):
    member = member or ctx.author
    embed = discord.Embed(title=f"Avatar de {member}", color=member.color)
    embed.set_image(url=member.display_avatar.url)
    embed.description = f"[Lien direct]({member.display_avatar.url})"
    await ctx.send(embed=embed)

@bot.command(name="banner")
async def banner(ctx, member: discord.Member = None):
    member = member or ctx.author
    user = await bot.fetch_user(member.id)
    if not user.banner:
        return await ctx.send(embed=embed_error("Cet utilisateur n'a pas de bannière."))
    embed = discord.Embed(title=f"Bannière de {member}", color=member.color)
    embed.set_image(url=user.banner.url)
    await ctx.send(embed=embed)

@bot.command(name="roleinfo", aliases=["ri"])
async def roleinfo(ctx, role: discord.Role):
    await role_info(ctx, role)

@bot.command(name="channelinfo", aliases=["chi"])
async def channelinfo(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    embed = embed_info(f"# {channel.name}")
    embed.add_field(name="ID", value=str(channel.id))
    embed.add_field(name="Catégorie", value=channel.category.name if channel.category else "Aucune")
    embed.add_field(name="NSFW", value="✅" if channel.is_nsfw() else "❌")
    embed.add_field(name="Slowmode", value=f"{channel.slowmode_delay}s")
    embed.add_field(name="Sujet", value=channel.topic or "Aucun", inline=False)
    embed.add_field(name="Créé le", value=channel.created_at.strftime("%d/%m/%Y"))
    await ctx.send(embed=embed)

@bot.command(name="botinfo", aliases=["bi"])
async def botinfo(ctx):
    uptime = datetime.datetime.utcnow() - bot.start_time
    h, rem = divmod(int(uptime.total_seconds()), 3600)
    m, s = divmod(rem, 60)
    embed = embed_info(f"🤖 {bot.user.name}")
    embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.add_field(name="ID", value=str(bot.user.id))
    embed.add_field(name="Serveurs", value=str(len(bot.guilds)))
    embed.add_field(name="Membres", value=str(sum(g.member_count for g in bot.guilds)))
    embed.add_field(name="Uptime", value=f"{h}h {m}m {s}s")
    embed.add_field(name="Préfixe", value=PREFIX)
    embed.add_field(name="Commandes", value=str(len(bot.commands)))
    embed.add_field(name="discord.py", value=discord.__version__)
    await ctx.send(embed=embed)

@bot.command(name="ping")
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.send(embed=embed_info("🏓 Pong !", f"Latence : **{latency}ms**"))

@bot.command(name="uptime")
async def uptime(ctx):
    delta = datetime.datetime.utcnow() - bot.start_time
    h, rem = divmod(int(delta.total_seconds()), 3600)
    m, s = divmod(rem, 60)
    await ctx.send(embed=embed_info("⏱️ Uptime", f"**{h}h {m}m {s}s**"))

@bot.command(name="membercount", aliases=["mc"])
async def membercount(ctx):
    g = ctx.guild
    embed = embed_info("👥 Membres")
    embed.add_field(name="Total", value=str(g.member_count))
    embed.add_field(name="Humains", value=str(sum(1 for m in g.members if not m.bot)))
    embed.add_field(name="Bots", value=str(sum(1 for m in g.members if m.bot)))
    await ctx.send(embed=embed)

@bot.command(name="boosts")
async def boosts(ctx):
    g = ctx.guild
    boosters = g.premium_subscribers
    text = "\n".join([f"• {b.mention}" for b in boosters[:20]])
    if len(boosters) > 20:
        text += f"\n... et {len(boosters) - 20} de plus."
    embed = embed_info(f"💎 Boosts — Niveau {g.premium_tier}",
                       f"**{g.premium_subscription_count}** boosts\n**{len(boosters)}** boosteur(s)\n\n{text}")
    await ctx.send(embed=embed)

@bot.command(name="perms", aliases=["permissions"])
async def perms(ctx, member: discord.Member = None, channel: discord.TextChannel = None):
    member = member or ctx.author
    channel = channel or ctx.channel
    perms_list = channel.permissions_for(member)
    allowed = [p.replace("_", " ").title() for p, v in perms_list if v]
    denied = [p.replace("_", " ").title() for p, v in perms_list if not v]
    embed = embed_info(f"Permissions de {member} dans #{channel.name}")
    embed.add_field(name="✅ Autorisé", value="\n".join(allowed[:15]) or "Aucune", inline=True)
    embed.add_field(name="❌ Refusé", value="\n".join(denied[:15]) or "Aucune", inline=True)
    await ctx.send(embed=embed)

@bot.command(name="id")
async def id_cmd(ctx, *, target: str = None):
    if target is None:
        await ctx.send(embed=embed_info("ID", f"Toi : `{ctx.author.id}`\nServeur : `{ctx.guild.id}`\nSalon : `{ctx.channel.id}`"))
    else:
        await ctx.send(embed=embed_info("ID", f"`{target}` — utilise une mention ou un nom exact."))

@bot.command(name="joined")
async def joined(ctx, member: discord.Member = None):
    member = member or ctx.author
    if not member.joined_at:
        return await ctx.send(embed=embed_error("Date d'arrivée inconnue."))
    delta = datetime.datetime.utcnow() - member.joined_at.replace(tzinfo=None)
    await ctx.send(embed=embed_info(f"Arrivée de {member}",
                                    f"Le {member.joined_at.strftime('%d/%m/%Y à %H:%M')} (il y a {delta.days} jours)"))

@bot.command(name="invites")
@commands.has_permissions(manage_guild=True)
async def invites(ctx, member: discord.Member = None):
    member = member or ctx.author
    guild_invites = await ctx.guild.invites()
    user_invites = [i for i in guild_invites if i.inviter == member]
    total = sum(i.uses for i in user_invites)
    await ctx.send(embed=embed_info(f"Invitations de {member}", f"**{total}** utilisation(s) au total ({len(user_invites)} lien(s))"))

@bot.command(name="invitebot")
async def invitebot(ctx):
    url = discord.utils.oauth_url(bot.user.id, permissions=discord.Permissions(8))
    embed = embed_info("🔗 Inviter le bot", f"[Clique ici pour inviter !]({url})")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
#                          GIVEAWAY
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="gstart", aliases=["giveaway"])
@is_mod()
async def gstart(ctx, duration: str = "1h", winners: int = 1, *, prize: str = "Mystère"):
    secs = parse_duration(duration)
    if secs == 0:
        return await ctx.send(embed=embed_error("Durée invalide. Ex : `1h`, `30m`, `2d`"))
    end_time = int(time.time()) + secs
    embed = discord.Embed(
        title="🎉 GIVEAWAY 🎉",
        description=f"**Prix :** {prize}\n**Durée :** {format_duration(secs)}\n**Gagnant(s) :** {winners}\n**Fin :** <t:{end_time}:R>\n\nRéagis avec 🎉 pour participer !",
        color=discord.Color.gold(),
        timestamp=datetime.datetime.utcnow()
    )
    embed.set_footer(text=f"Organisé par {ctx.author}")
    msg = await ctx.send(embed=embed)
    await msg.add_reaction("🎉")
    giveaways[msg.id] = {
        "channel_id": ctx.channel.id,
        "guild_id": ctx.guild.id,
        "prize": prize,
        "winners": winners,
        "end_time": end_time,
        "host": str(ctx.author)
    }
    await asyncio.sleep(secs)
    if msg.id in giveaways:
        await _end_giveaway(msg.id)

async def _end_giveaway(message_id: int):
    if message_id not in giveaways:
        return
    gaw = giveaways[message_id]
    channel = bot.get_channel(gaw["channel_id"])
    if not channel:
        return
    try:
        msg = await channel.fetch_message(message_id)
    except:
        del giveaways[message_id]
        return
    reaction = discord.utils.get(msg.reactions, emoji="🎉")
    if not reaction:
        await channel.send(embed=embed_error("Aucun participant au giveaway."))
        del giveaways[message_id]
        return
    users = [u async for u in reaction.users() if not u.bot]
    if not users:
        await channel.send(embed=embed_error("Aucun participant au giveaway."))
        del giveaways[message_id]
        return
    n = min(gaw["winners"], len(users))
    winners = random.sample(users, n)
    winners_mentions = " ".join([w.mention for w in winners])
    embed = discord.Embed(
        title="🎉 Giveaway Terminé !",
        description=f"**Prix :** {gaw['prize']}\n**Gagnant(s) :** {winners_mentions}",
        color=discord.Color.gold()
    )
    await channel.send(content=winners_mentions, embed=embed)
    del giveaways[message_id]

@bot.command(name="gend")
@is_mod()
async def gend(ctx, message_id: int):
    if message_id not in giveaways:
        return await ctx.send(embed=embed_error("Giveaway introuvable."))
    await _end_giveaway(message_id)

@bot.command(name="greroll")
@is_mod()
async def greroll(ctx, message_id: int, winners: int = 1):
    try:
        msg = await ctx.channel.fetch_message(message_id)
    except:
        return await ctx.send(embed=embed_error("Message introuvable."))
    reaction = discord.utils.get(msg.reactions, emoji="🎉")
    if not reaction:
        return await ctx.send(embed=embed_error("Aucune réaction trouvée."))
    users = [u async for u in reaction.users() if not u.bot]
    if not users:
        return await ctx.send(embed=embed_error("Aucun participant."))
    n = min(winners, len(users))
    new_winners = random.sample(users, n)
    mentions = " ".join([w.mention for w in new_winners])
    await ctx.send(embed=embed_success(f"🎉 Nouveau(x) gagnant(s) : {mentions}"))

@bot.command(name="glist")
@is_mod()
async def glist(ctx):
    active = {k: v for k, v in giveaways.items() if v["guild_id"] == ctx.guild.id}
    if not active:
        return await ctx.send(embed=embed_info("Giveaways actifs", "Aucun giveaway en cours."))
    text = "\n".join([f"• **{v['prize']}** — <t:{v['end_time']}:R> — ID: `{k}`" for k, v in active.items()])
    await ctx.send(embed=embed_info(f"🎉 Giveaways actifs ({len(active)})", text))

# ═══════════════════════════════════════════════════════════════════════════════
#                          AUTO-MOD
# ═══════════════════════════════════════════════════════════════════════════════

@bot.group(name="automod", invoke_without_command=True)
@is_admin()
async def automod_group(ctx):
    am = automod_config[ctx.guild.id]
    embed = embed_info("🛡️ Configuration Auto-Mod")
    embed.add_field(name="Anti-spam", value="✅" if am["antispam"] else "❌")
    embed.add_field(name="Anti-lien", value="✅" if am["antilink"] else "❌")
    embed.add_field(name="Anti-invitation", value="✅" if am["antiinvite"] else "❌")
    embed.add_field(name="Max mentions", value=str(am["maxmentions"]) if am["maxmentions"] else "Désactivé")
    embed.add_field(name="Mots interdits", value=str(len(am["badwords"])) + " mot(s)")
    await ctx.send(embed=embed)

@automod_group.command(name="antispam")
@is_admin()
async def automod_antispam(ctx, status: str = "on"):
    automod_config[ctx.guild.id]["antispam"] = status.lower() in ["on", "oui", "true", "1"]
    s = "activé" if automod_config[ctx.guild.id]["antispam"] else "désactivé"
    await ctx.send(embed=embed_success(f"Anti-spam **{s}**."))

@automod_group.command(name="antilink")
@is_admin()
async def automod_antilink(ctx, status: str = "on"):
    automod_config[ctx.guild.id]["antilink"] = status.lower() in ["on", "oui", "true", "1"]
    s = "activé" if automod_config[ctx.guild.id]["antilink"] else "désactivé"
    await ctx.send(embed=embed_success(f"Anti-lien **{s}**."))

@automod_group.command(name="antiinvite")
@is_admin()
async def automod_antiinvite(ctx, status: str = "on"):
    automod_config[ctx.guild.id]["antiinvite"] = status.lower() in ["on", "oui", "true", "1"]
    s = "activé" if automod_config[ctx.guild.id]["antiinvite"] else "désactivé"
    await ctx.send(embed=embed_success(f"Anti-invitation **{s}**."))

@automod_group.command(name="maxmentions")
@is_admin()
async def automod_maxmentions(ctx, amount: int = 0):
    automod_config[ctx.guild.id]["maxmentions"] = amount
    if amount == 0:
        await ctx.send(embed=embed_success("Limite de mentions **désactivée**."))
    else:
        await ctx.send(embed=embed_success(f"Max mentions fixé à **{amount}**."))

@automod_group.group(name="badwords", invoke_without_command=True)
@is_admin()
async def automod_badwords(ctx):
    words = automod_config[ctx.guild.id]["badwords"]
    await ctx.send(embed=embed_info("Mots interdits", ", ".join(f"`{w}`" for w in words) or "Aucun"))

@automod_badwords.command(name="add")
@is_admin()
async def badwords_add(ctx, *, word: str):
    automod_config[ctx.guild.id]["badwords"].append(word.lower())
    await ctx.send(embed=embed_success(f"Mot `{word}` ajouté à la liste."))

@automod_badwords.command(name="remove")
@is_admin()
async def badwords_remove(ctx, *, word: str):
    try:
        automod_config[ctx.guild.id]["badwords"].remove(word.lower())
        await ctx.send(embed=embed_success(f"Mot `{word}` retiré."))
    except ValueError:
        await ctx.send(embed=embed_error("Mot introuvable dans la liste."))

@automod_badwords.command(name="clear")
@is_admin()
async def badwords_clear(ctx):
    automod_config[ctx.guild.id]["badwords"] = []
    await ctx.send(embed=embed_success("Liste de mots interdits vidée."))

# ═══════════════════════════════════════════════════════════════════════════════
#                          LOGS
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="setlog")
@is_admin()
async def setlog(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    gd = get_guild_data(ctx.guild.id)
    gd["log_channel"] = str(channel.id)
    save_data(data)
    await ctx.send(embed=embed_success(f"Salon de logs défini : {channel.mention}"))

@bot.command(name="removelog")
@is_admin()
async def removelog(ctx):
    gd = get_guild_data(ctx.guild.id)
    gd.pop("log_channel", None)
    save_data(data)
    await ctx.send(embed=embed_success("Salon de logs supprimé."))

# ═══════════════════════════════════════════════════════════════════════════════
#                          WELCOME / GOODBYE
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="setwelcome")
@is_admin()
async def setwelcome(ctx, channel: discord.TextChannel = None, *, message: str = None):
    channel = channel or ctx.channel
    gd = get_guild_data(ctx.guild.id)
    gd["welcome_channel"] = str(channel.id)
    if message:
        gd["welcome_message"] = message
    save_data(data)
    await ctx.send(embed=embed_success(f"Message de bienvenue configuré dans {channel.mention}.\nVariables : `{{mention}}` `{{user}}` `{{server}}` `{{count}}`"))

@bot.command(name="setgoodbye")
@is_admin()
async def setgoodbye(ctx, channel: discord.TextChannel = None, *, message: str = None):
    channel = channel or ctx.channel
    gd = get_guild_data(ctx.guild.id)
    gd["goodbye_channel"] = str(channel.id)
    if message:
        gd["goodbye_message"] = message
    save_data(data)
    await ctx.send(embed=embed_success(f"Message d'au revoir configuré dans {channel.mention}."))

@bot.command(name="testwelcome")
@is_admin()
async def testwelcome(ctx):
    gd = get_guild_data(ctx.guild.id)
    wm = gd.get("welcome_message", "Bienvenue {mention} sur **{server}** ! 🎉")
    msg = wm.replace("{mention}", ctx.author.mention)\
             .replace("{user}", str(ctx.author))\
             .replace("{server}", ctx.guild.name)\
             .replace("{count}", str(ctx.guild.member_count))
    embed = discord.Embed(description=msg, color=discord.Color.green())
    embed.set_thumbnail(url=ctx.author.display_avatar.url)
    await ctx.send(embed=embed)

@bot.command(name="testgoodbye")
@is_admin()
async def testgoodbye(ctx):
    gd = get_guild_data(ctx.guild.id)
    bm = gd.get("goodbye_message", "Au revoir **{user}** ! 😢")
    msg = bm.replace("{mention}", ctx.author.mention)\
             .replace("{user}", str(ctx.author))\
             .replace("{server}", ctx.guild.name)\
             .replace("{count}", str(ctx.guild.member_count))
    embed = discord.Embed(description=msg, color=discord.Color.red())
    embed.set_thumbnail(url=ctx.author.display_avatar.url)
    await ctx.send(embed=embed)

@bot.command(name="setwelcomemsg")
@is_admin()
async def setwelcomemsg(ctx, *, message: str):
    gd = get_guild_data(ctx.guild.id)
    gd["welcome_message"] = message
    save_data(data)
    await ctx.send(embed=embed_success(f"Message de bienvenue mis à jour."))

@bot.command(name="setgoodbyemsg")
@is_admin()
async def setgoodbyemsg(ctx, *, message: str):
    gd = get_guild_data(ctx.guild.id)
    gd["goodbye_message"] = message
    save_data(data)
    await ctx.send(embed=embed_success(f"Message d'au revoir mis à jour."))

# ═══════════════════════════════════════════════════════════════════════════════
#                          UTILITAIRE
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="poll", aliases=["sondage"])
@is_mod()
async def poll(ctx, *, question: str):
    embed = discord.Embed(
        title="📊 Sondage",
        description=question,
        color=discord.Color.blurple(),
        timestamp=datetime.datetime.utcnow()
    )
    embed.set_footer(text=f"Sondage de {ctx.author}")
    msg = await ctx.send(embed=embed)
    await msg.add_reaction("✅")
    await msg.add_reaction("❌")
    await msg.add_reaction("🤷")
    await ctx.message.delete()

@bot.command(name="quickpoll", aliases=["qp"])
@is_mod()
async def quickpoll(ctx, question: str, *options):
    if len(options) < 2 or len(options) > 10:
        return await ctx.send(embed=embed_error("Entre 2 et 10 options. Ex: `!qp \"Question?\" \"Option1\" \"Option2\"`"))
    emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    description = "\n".join([f"{emojis[i]} {opt}" for i, opt in enumerate(options)])
    embed = discord.Embed(title=f"📊 {question}", description=description, color=discord.Color.blurple())
    embed.set_footer(text=f"Sondage de {ctx.author}")
    msg = await ctx.send(embed=embed)
    for i in range(len(options)):
        await msg.add_reaction(emojis[i])
    await ctx.message.delete()

@bot.command(name="remind", aliases=["rappel"])
async def remind(ctx, duration: str, *, message: str = "Rappel !"):
    secs = parse_duration(duration)
    if secs == 0:
        return await ctx.send(embed=embed_error("Durée invalide."))
    reminders.append({
        "user_id": ctx.author.id,
        "channel_id": ctx.channel.id,
        "message": message,
        "end": time.time() + secs
    })
    await ctx.send(embed=embed_success(f"Rappel dans **{format_duration(secs)}** : {message}"))

@bot.command(name="afk")
async def afk(ctx, *, reason: str = "AFK"):
    afk_users[ctx.author.id] = reason
    await ctx.send(embed=embed_success(f"**{ctx.author.mention}** est maintenant AFK : {reason}"))

@bot.command(name="snipe")
@is_mod()
async def snipe(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    snap = snipe_cache.get(channel.id)
    if not snap:
        return await ctx.send(embed=embed_error("Aucun message supprimé en cache."))
    embed = discord.Embed(
        description=snap["content"] or "(Pas de contenu)",
        color=discord.Color.red(),
        timestamp=datetime.datetime.fromisoformat(snap["time"])
    )
    embed.set_author(name=snap["author"], icon_url=snap["avatar"])
    embed.set_footer(text=f"Supprimé dans #{channel.name}")
    await ctx.send(embed=embed)

@bot.command(name="editsnipe", aliases=["esnipe"])
@is_mod()
async def editsnipe(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    snap = edit_snipe_cache.get(channel.id)
    if not snap:
        return await ctx.send(embed=embed_error("Aucun message modifié en cache."))
    embed = discord.Embed(color=discord.Color.orange(), timestamp=datetime.datetime.fromisoformat(snap["time"]))
    embed.set_author(name=snap["author"], icon_url=snap["avatar"])
    embed.add_field(name="Avant", value=snap["before"] or "(vide)", inline=False)
    embed.add_field(name="Après", value=snap["after"] or "(vide)", inline=False)
    await ctx.send(embed=embed)

@bot.command(name="say")
@is_mod()
async def say(ctx, channel: discord.TextChannel = None, *, message: str):
    channel = channel or ctx.channel
    await ctx.message.delete()
    await channel.send(message)

@bot.command(name="embed_cmd", aliases=["embed"])
@is_mod()
async def embed_cmd(ctx, channel: discord.TextChannel = None, title: str = "Titre", *, description: str = "Description"):
    channel = channel or ctx.channel
    await ctx.message.delete()
    embed = discord.Embed(title=title, description=description, color=discord.Color.blurple(),
                          timestamp=datetime.datetime.utcnow())
    embed.set_footer(text=ctx.guild.name)
    await channel.send(embed=embed)

@bot.command(name="announce", aliases=["annonce"])
@is_mod()
async def announce(ctx, channel: discord.TextChannel = None, *, message: str):
    channel = channel or ctx.channel
    await ctx.message.delete()
    embed = discord.Embed(
        title="📢 Annonce",
        description=message,
        color=discord.Color.gold(),
        timestamp=datetime.datetime.utcnow()
    )
    embed.set_footer(text=f"Annonce de {ctx.guild.name}")
    await channel.send(embed=embed)

@bot.command(name="dm")
@is_mod()
async def dm(ctx, member: discord.Member, *, message: str):
    try:
        await member.send(embed=discord.Embed(
            title=f"Message de {ctx.guild.name}",
            description=message,
            color=discord.Color.blurple()
        ))
        await ctx.send(embed=embed_success(f"Message envoyé à **{member}**."))
    except discord.Forbidden:
        await ctx.send(embed=embed_error("Impossible d'envoyer un DM à cet utilisateur."))

@bot.command(name="steal")
@commands.has_permissions(manage_emojis=True)
async def steal(ctx, emoji: str, name: str = None):
    match = re.match(r"<a?:(\w+):(\d+)>", emoji)
    if not match:
        return await ctx.send(embed=embed_error("Emoji personnalisé invalide."))
    emoji_name = name or match.group(1)
    emoji_id = match.group(2)
    is_animated = emoji.startswith("<a:")
    ext = "gif" if is_animated else "png"
    url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}"
    import aiohttp
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status != 200:
                return await ctx.send(embed=embed_error("Impossible de récupérer l'emoji."))
            img_data = await resp.read()
    new_emoji = await ctx.guild.create_custom_emoji(name=emoji_name, image=img_data)
    await ctx.send(embed=embed_success(f"Emoji {new_emoji} `:{new_emoji.name}:` ajouté !"))

@bot.command(name="addemoji")
@commands.has_permissions(manage_emojis=True)
async def addemoji(ctx, name: str, url: str):
    import aiohttp
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status != 200:
                return await ctx.send(embed=embed_error("URL invalide."))
            img_data = await resp.read()
    new_emoji = await ctx.guild.create_custom_emoji(name=name, image=img_data)
    await ctx.send(embed=embed_success(f"Emoji {new_emoji} ajouté !"))

@bot.command(name="delemoji")
@commands.has_permissions(manage_emojis=True)
async def delemoji(ctx, emoji: discord.Emoji):
    name = emoji.name
    await emoji.delete()
    await ctx.send(embed=embed_success(f"Emoji **:{name}:** supprimé."))

@bot.command(name="listemojis")
async def listemojis(ctx):
    emojis = ctx.guild.emojis
    text = " ".join([str(e) for e in emojis[:30]])
    if len(emojis) > 30:
        text += f"\n... et {len(emojis) - 30} de plus."
    await ctx.send(embed=embed_info(f"Emojis ({len(emojis)})", text or "Aucun"))

@bot.command(name="sticker")
async def sticker(ctx):
    stickers = ctx.guild.stickers
    text = "\n".join([f"• {s.name}" for s in stickers[:20]])
    await ctx.send(embed=embed_info(f"Stickers ({len(stickers)})", text or "Aucun"))

# ═══════════════════════════════════════════════════════════════════════════════
#                          REACTION ROLES
# ═══════════════════════════════════════════════════════════════════════════════

@bot.group(name="rr", invoke_without_command=True)
@is_admin()
async def rr_group(ctx):
    await ctx.send(embed=embed_info("Reaction Roles", "`!rr create [#salon] [message_id] [emoji] [@role]`\n`!rr remove [message_id] [emoji]`\n`!rr list`"))

@rr_group.command(name="create")
@is_admin()
async def rr_create(ctx, channel: discord.TextChannel, message_id: int, emoji: str, role: discord.Role):
    gid = str(ctx.guild.id)
    mid = str(message_id)
    if gid not in reaction_roles:
        reaction_roles[gid] = {}
    if mid not in reaction_roles[gid]:
        reaction_roles[gid][mid] = {}
    reaction_roles[gid][mid][emoji] = str(role.id)
    try:
        msg = await channel.fetch_message(message_id)
        await msg.add_reaction(emoji)
    except:
        pass
    await ctx.send(embed=embed_success(f"Reaction role créé : {emoji} → {role.mention} (message `{message_id}`)"))

@rr_group.command(name="remove")
@is_admin()
async def rr_remove(ctx, message_id: int, emoji: str):
    gid = str(ctx.guild.id)
    mid = str(message_id)
    if gid in reaction_roles and mid in reaction_roles[gid]:
        reaction_roles[gid][mid].pop(emoji, None)
        await ctx.send(embed=embed_success(f"Reaction role retiré."))
    else:
        await ctx.send(embed=embed_error("Reaction role introuvable."))

@rr_group.command(name="list")
@is_admin()
async def rr_list(ctx):
    gid = str(ctx.guild.id)
    if gid not in reaction_roles or not reaction_roles[gid]:
        return await ctx.send(embed=embed_info("Reaction Roles", "Aucun reaction role configuré."))
    text = ""
    for mid, emojis in reaction_roles[gid].items():
        for emoji, rid in emojis.items():
            role = ctx.guild.get_role(int(rid))
            text += f"• Message `{mid}` — {emoji} → {role.mention if role else rid}\n"
    await ctx.send(embed=embed_info("Reaction Roles", text))

# ═══════════════════════════════════════════════════════════════════════════════
#                          STATS
# ═══════════════════════════════════════════════════════════════════════════════

@bot.group(name="stats", invoke_without_command=True)
async def stats_group(ctx):
    g = ctx.guild
    online = sum(1 for m in g.members if m.status != discord.Status.offline and not m.bot)
    embed = embed_info(f"📈 Stats — {g.name}")
    embed.add_field(name="Membres", value=str(g.member_count))
    embed.add_field(name="En ligne", value=str(online))
    embed.add_field(name="Bots", value=str(sum(1 for m in g.members if m.bot)))
    embed.add_field(name="Salons texte", value=str(len(g.text_channels)))
    embed.add_field(name="Salons vocaux", value=str(len(g.voice_channels)))
    embed.add_field(name="Rôles", value=str(len(g.roles)))
    embed.add_field(name="Emojis", value=str(len(g.emojis)))
    embed.add_field(name="Boosts", value=f"Niveau {g.premium_tier}")
    await ctx.send(embed=embed)

@stats_group.command(name="user")
async def stats_user(ctx, member: discord.Member = None):
    member = member or ctx.author
    embed = embed_info(f"📈 Stats — {member}")
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Statut", value=str(member.status).capitalize())
    embed.add_field(name="Activité", value=str(member.activity.name) if member.activity else "Aucune")
    embed.add_field(name="Avertissements", value=str(len(warnings_db[ctx.guild.id][member.id])))
    embed.add_field(name="Rôles", value=str(len(member.roles) - 1))
    embed.add_field(name="Nitro", value="✅" if member.premium_since else "❌")
    embed.add_field(name="Rejoint le", value=member.joined_at.strftime("%d/%m/%Y") if member.joined_at else "?")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
#                          SYSTÈME DE TICKETS
# ═══════════════════════════════════════════════════════════════════════════════

class TicketView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="📩 Ouvrir un ticket", style=discord.ButtonStyle.primary, custom_id="open_ticket")
    async def open_ticket(self, interaction: discord.Interaction, button: Button):
        guild = interaction.guild
        gd = get_guild_data(guild.id)
        category_id = gd.get("ticket_category")
        support_role_id = gd.get("ticket_support_role")

        existing = discord.utils.get(
            guild.text_channels,
            name=f"ticket-{interaction.user.name.lower().replace(' ', '-')}"
        )
        if existing:
            return await interaction.response.send_message(
                embed=embed_error(f"Tu as déjà un ticket ouvert : {existing.mention}"),
                ephemeral=True
            )

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True
            )
        }
        if support_role_id:
            support_role = guild.get_role(int(support_role_id))
            if support_role:
                overwrites[support_role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True
                )

        category = guild.get_channel(int(category_id)) if category_id else None
        channel = await guild.create_text_channel(
            f"ticket-{interaction.user.name.replace(' ', '-').lower()}",
            category=category,
            overwrites=overwrites,
            topic=f"Ticket de {interaction.user} | ID: {interaction.user.id}"
        )

        close_view = TicketCloseView()
        embed = discord.Embed(
            title="🎫 Ticket Ouvert",
            description=f"Bonjour {interaction.user.mention} ! L'équipe de support va t'aider dès que possible.\n\nClique sur le bouton ci-dessous pour fermer ce ticket.",
            color=discord.Color.green()
        )
        embed.set_footer(text=f"ID: {interaction.user.id}")
        await channel.send(
            content=interaction.user.mention + (f" | <@&{support_role_id}>" if support_role_id else ""),
            embed=embed,
            view=close_view
        )
        await interaction.response.send_message(
            embed=embed_success(f"Ticket ouvert ! → {channel.mention}"),
            ephemeral=True
        )

class TicketCloseView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🔒 Fermer le ticket", style=discord.ButtonStyle.danger, custom_id="close_ticket")
    async def close_ticket(self, interaction: discord.Interaction, button: Button):
        await interaction.response.send_message(embed=embed_info("Fermeture...", "Le ticket sera fermé dans 5 secondes."))
        await asyncio.sleep(5)
        await interaction.channel.delete(reason=f"Ticket fermé par {interaction.user}")

@bot.group(name="ticket", invoke_without_command=True)
async def ticket_group(ctx):
    await ctx.send(embed=embed_info("Tickets", "`!ticket setup [#salon] [catégorie] [@role_support]`\n`!ticket close`\n`!ticket add @user`\n`!ticket remove @user`\n`!ticket list`\n`!ticket rename [nom]`"))

@ticket_group.command(name="setup")
@is_admin()
async def ticket_setup(ctx, channel: discord.TextChannel = None, category: discord.CategoryChannel = None, support_role: discord.Role = None):
    channel = channel or ctx.channel
    gd = get_guild_data(ctx.guild.id)
    if category:
        gd["ticket_category"] = str(category.id)
    if support_role:
        gd["ticket_support_role"] = str(support_role.id)
    save_data(data)

    embed = discord.Embed(
        title="🎫 Support",
        description="Clique sur le bouton ci-dessous pour ouvrir un ticket de support.\n\nNotre équipe te répondra dès que possible !",
        color=discord.Color.blurple()
    )
    embed.set_footer(text=ctx.guild.name)
    await channel.send(embed=embed, view=TicketView())
    await ctx.send(embed=embed_success(f"Système de tickets configuré dans {channel.mention} !"))

@ticket_group.command(name="close")
async def ticket_close(ctx):
    if not ctx.channel.name.startswith("ticket-"):
        return await ctx.send(embed=embed_error("Utilise cette commande dans un salon de ticket."))
    await ctx.send(embed=embed_info("Fermeture...", "Ce ticket sera fermé dans 5 secondes."))
    await asyncio.sleep(5)
    await ctx.channel.delete(reason=f"Ticket fermé par {ctx.author}")

@ticket_group.command(name="add")
@is_mod()
async def ticket_add(ctx, member: discord.Member):
    if not ctx.channel.name.startswith("ticket-"):
        return await ctx.send(embed=embed_error("Utilise cette commande dans un salon de ticket."))
    await ctx.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
    await ctx.send(embed=embed_success(f"**{member}** ajouté au ticket."))

@ticket_group.command(name="remove")
@is_mod()
async def ticket_remove(ctx, member: discord.Member):
    if not ctx.channel.name.startswith("ticket-"):
        return await ctx.send(embed=embed_error("Utilise cette commande dans un salon de ticket."))
    await ctx.channel.set_permissions(member, overwrite=None)
    await ctx.send(embed=embed_success(f"**{member}** retiré du ticket."))

@ticket_group.command(name="list")
@is_mod()
async def ticket_list(ctx):
    tickets = [ch for ch in ctx.guild.text_channels if ch.name.startswith("ticket-")]
    if not tickets:
        return await ctx.send(embed=embed_info("Tickets ouverts", "Aucun ticket ouvert."))
    text = "\n".join([f"• {ch.mention} ({ch.topic or 'Pas de sujet'})" for ch in tickets[:20]])
    await ctx.send(embed=embed_info(f"🎫 Tickets ouverts ({len(tickets)})", text))

@ticket_group.command(name="open")
@is_admin()
async def ticket_open(ctx, category: discord.CategoryChannel):
    """Définit la catégorie où seront créés les nouveaux tickets."""
    gd = get_guild_data(ctx.guild.id)
    gd["ticket_category"] = str(category.id)
    save_data(data)
    await ctx.send(embed=embed_success(
        f"✅ Catégorie des tickets définie : **{category.name}**\n"
        f"Tous les nouveaux tickets ouverts seront placés dans cette catégorie."
    ))

@ticket_group.command(name="rename", usage="[#ticket] <nouveau_nom>")
@is_mod()
async def ticket_rename(ctx, channel_or_name: str = None, *, name: str = None):
    """
    Utilisation :
      !ticket rename <nouveau_nom>           → renomme le ticket actuel
      !ticket rename [#ticket] <nouveau_nom> → renomme le ticket mentionné
    """
    target_channel = None

    # Cas 1 : un salon est mentionné en premier argument
    if channel_or_name and channel_or_name.startswith("<#") and channel_or_name.endswith(">"):
        channel_id = int(channel_or_name.strip("<#>"))
        target_channel = ctx.guild.get_channel(channel_id)
        if not target_channel:
            return await ctx.send(embed=embed_error("Salon introuvable."))
        if not name:
            return await ctx.send(embed=embed_error("Fournis un nouveau nom. Ex : `!ticket rename #ticket-jean Commande`"))
    else:
        # Cas 2 : pas de salon → on renomme le salon actuel
        target_channel = ctx.channel
        # Recompose le nom complet depuis les deux args
        name = " ".join(filter(None, [channel_or_name, name]))
        if not name:
            return await ctx.send(embed=embed_error("Fournis un nouveau nom. Ex : `!ticket rename Commande`"))

    if not target_channel.name.startswith("ticket-"):
        return await ctx.send(embed=embed_error(f"**{target_channel.name}** n'est pas un salon de ticket."))

    old_name = target_channel.name
    new_name = f"ticket-{name.replace(' ', '-').lower()}"
    await target_channel.edit(name=new_name)
    await ctx.send(embed=embed_success(f"Ticket **{old_name}** renommé en **{new_name}**."))

@ticket_group.command(name="transcript")
@is_mod()
async def ticket_transcript(ctx):
    if not ctx.channel.name.startswith("ticket-"):
        return await ctx.send(embed=embed_error("Utilise dans un salon de ticket."))
    messages = [msg async for msg in ctx.channel.history(limit=200)]
    messages.reverse()
    content = f"Transcript — {ctx.channel.name}\n{'='*50}\n"
    for msg in messages:
        content += f"[{msg.created_at.strftime('%d/%m/%Y %H:%M')}] {msg.author}: {msg.content}\n"
    with open(f"transcript-{ctx.channel.name}.txt", "w", encoding="utf-8") as f:
        f.write(content)
    await ctx.send(
        embed=embed_success("Transcript généré !"),
        file=discord.File(f"transcript-{ctx.channel.name}.txt")
    )
    import os as _os
    _os.remove(f"transcript-{ctx.channel.name}.txt")

# ═══════════════════════════════════════════════════════════════════════════════
#                          ANTI-RAID
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="antiraid")
@is_admin()
async def antiraid(ctx, status: str = "on"):
    gd = get_guild_data(ctx.guild.id)
    enabled = status.lower() in ["on", "oui", "true", "1"]
    gd["antiraid"] = enabled
    save_data(data)
    if enabled:
        await ctx.guild.edit(verification_level=discord.VerificationLevel.high)
        await ctx.send(embed=embed_success("🛡️ Anti-raid activé (vérification élevée)."))
    else:
        await ctx.guild.edit(verification_level=discord.VerificationLevel.low)
        await ctx.send(embed=embed_success("Anti-raid désactivé."))

@bot.command(name="lockserver")
@is_admin()
async def lockserver(ctx):
    await ctx.guild.edit(verification_level=discord.VerificationLevel.highest)
    await ctx.send(embed=embed_success("🔒 Serveur verrouillé — vérification maximale activée."))
    await log_action(ctx.guild, "🔒 LOCK SERVEUR", f"Par : {ctx.author.mention}", discord.Color.red())

@bot.command(name="unlockserver")
@is_admin()
async def unlockserver(ctx):
    await ctx.guild.edit(verification_level=discord.VerificationLevel.low)
    await ctx.send(embed=embed_success("🔓 Serveur déverrouillé — vérification normale."))

# ═══════════════════════════════════════════════════════════════════════════════
#                          CONFIGURATION SERVEUR
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="setprefix")
@is_admin()
async def setprefix(ctx, new_prefix: str):
    bot.command_prefix = new_prefix
    await ctx.send(embed=embed_success(f"Préfixe changé en `{new_prefix}` (redémarre le bot pour rendre permanent)."))

@bot.command(name="setnick")
@commands.has_permissions(manage_nicknames=True)
async def setnick(ctx, *, nick: str = None):
    await ctx.guild.me.edit(nick=nick)
    await ctx.send(embed=embed_success(f"Pseudo du bot changé en **{nick or 'réinitialisé'}**."))

@bot.command(name="servericon")
async def servericon(ctx):
    if not ctx.guild.icon:
        return await ctx.send(embed=embed_error("Ce serveur n'a pas d'icône."))
    embed = discord.Embed(title=f"Icône de {ctx.guild.name}", color=discord.Color.blurple())
    embed.set_image(url=ctx.guild.icon.url)
    await ctx.send(embed=embed)

@bot.command(name="serverbanner")
async def serverbanner(ctx):
    if not ctx.guild.banner:
        return await ctx.send(embed=embed_error("Ce serveur n'a pas de bannière."))
    embed = discord.Embed(title=f"Bannière de {ctx.guild.name}", color=discord.Color.blurple())
    embed.set_image(url=ctx.guild.banner.url)
    await ctx.send(embed=embed)

@bot.command(name="prune")
@commands.has_permissions(kick_members=True)
async def prune(ctx, days: int = 7):
    if days < 1 or days > 30:
        return await ctx.send(embed=embed_error("Entre 1 et 30 jours."))
    count = await ctx.guild.prune_members(days=days, compute_prune_count=True)
    await ctx.send(embed=embed_success(f"**{count}** membre(s) inactifs ({days}j) expulsés."))

@bot.command(name="createinvite")
@commands.has_permissions(create_instant_invite=True)
async def createinvite(ctx, channel: discord.TextChannel = None, max_uses: int = 0, max_age: int = 0):
    channel = channel or ctx.channel
    invite = await channel.create_invite(max_uses=max_uses, max_age=max_age)
    await ctx.send(embed=embed_info("🔗 Invitation créée", f"`{invite.url}`\nMax uses : {max_uses or '∞'} | Expire : {format_duration(max_age) if max_age else 'jamais'}"))

@bot.command(name="listinvites")
@commands.has_permissions(manage_guild=True)
async def listinvites(ctx):
    invites = await ctx.guild.invites()
    if not invites:
        return await ctx.send(embed=embed_info("Invitations", "Aucune invitation active."))
    text = "\n".join([f"• `{i.code}` — {i.inviter} — {i.uses} utilisations" for i in invites[:20]])
    await ctx.send(embed=embed_info(f"🔗 Invitations ({len(invites)})", text))

@bot.command(name="delinvite")
@commands.has_permissions(manage_guild=True)
async def delinvite(ctx, code: str):
    invites = await ctx.guild.invites()
    invite = discord.utils.get(invites, code=code)
    if not invite:
        return await ctx.send(embed=embed_error("Invitation introuvable."))
    await invite.delete()
    await ctx.send(embed=embed_success(f"Invitation `{code}` supprimée."))

@bot.command(name="clearinvites")
@commands.has_permissions(manage_guild=True)
async def clearinvites(ctx):
    invites = await ctx.guild.invites()
    for invite in invites:
        await invite.delete()
    await ctx.send(embed=embed_success(f"**{len(invites)}** invitation(s) supprimée(s)."))

# ═══════════════════════════════════════════════════════════════════════════════
#                          FUN / MODÉRATION ÉTENDUE
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="hackban")
@commands.has_permissions(ban_members=True)
async def hackban(ctx, user_id: int, *, reason: str = "Aucune raison"):
    try:
        user = await bot.fetch_user(user_id)
        await ctx.guild.ban(user, reason=f"{ctx.author}: {reason}")
        await ctx.send(embed=embed_success(f"**{user}** (`{user_id}`) banni (pas membre du serveur)."))
        await log_action(ctx.guild, "🔨 HACKBAN", f"Modérateur : {ctx.author.mention}\nUtilisateur : {user}\nRaison : {reason}", discord.Color.red())
    except discord.NotFound:
        await ctx.send(embed=embed_error("Utilisateur introuvable."))

@bot.command(name="massban")
@commands.has_permissions(ban_members=True)
@is_admin()
async def massban(ctx, *, user_ids: str):
    ids = [int(i.strip()) for i in user_ids.split() if i.strip().isdigit()]
    if not ids:
        return await ctx.send(embed=embed_error("Fournis des IDs séparés par des espaces."))
    banned = 0
    for uid in ids:
        try:
            user = await bot.fetch_user(uid)
            await ctx.guild.ban(user, reason=f"Massban par {ctx.author}")
            banned += 1
        except:
            pass
    await ctx.send(embed=embed_success(f"**{banned}/{len(ids)}** utilisateurs bannis."))

@bot.command(name="massdm")
@is_admin()
async def massdm(ctx, role: discord.Role, *, message: str):
    sent = 0
    failed = 0
    msg = await ctx.send(embed=embed_info("Envoi en cours...", f"Envoi à **{len(role.members)}** membres..."))
    for member in role.members:
        try:
            await member.send(embed=discord.Embed(
                title=f"Message de {ctx.guild.name}",
                description=message,
                color=discord.Color.blurple()
            ))
            sent += 1
        except:
            failed += 1
    await msg.edit(embed=embed_success(f"✅ Envoyé à **{sent}** membres. ❌ Échec : **{failed}**."))

@bot.command(name="slowmodeall")
@commands.has_permissions(manage_channels=True)
async def slowmodeall(ctx, seconds: int = 5):
    count = 0
    for channel in ctx.guild.text_channels:
        try:
            await channel.edit(slowmode_delay=seconds)
            count += 1
        except:
            pass
    await ctx.send(embed=embed_success(f"Slowmode de **{seconds}s** appliqué à **{count}** salons."))

@bot.command(name="unlockall")
@commands.has_permissions(manage_channels=True)
async def unlockall(ctx):
    count = 0
    for channel in ctx.guild.text_channels:
        overwrite = channel.overwrites_for(ctx.guild.default_role)
        overwrite.send_messages = None
        try:
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
            count += 1
        except:
            pass
    await ctx.send(embed=embed_success(f"**{count}** salons déverrouillés."))

@bot.command(name="mutechat")
@commands.has_permissions(manage_channels=True)
async def mutechat(ctx, member: discord.Member, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    await channel.set_permissions(member, send_messages=False)
    await ctx.send(embed=embed_success(f"**{member}** ne peut plus écrire dans {channel.mention}."))

@bot.command(name="unmutechat")
@commands.has_permissions(manage_channels=True)
async def unmutechat(ctx, member: discord.Member, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    await channel.set_permissions(member, send_messages=None)
    await ctx.send(embed=embed_success(f"**{member}** peut de nouveau écrire dans {channel.mention}."))

@bot.command(name="checkinvite")
async def checkinvite(ctx, code: str):
    try:
        invite = await bot.fetch_invite(code)
        embed = embed_info(f"Invitation : {code}")
        embed.add_field(name="Serveur", value=invite.guild.name if invite.guild else "Inconnu")
        embed.add_field(name="Membres", value=str(invite.approximate_member_count))
        embed.add_field(name="En ligne", value=str(invite.approximate_presence_count))
        embed.add_field(name="Inviteur", value=str(invite.inviter) if invite.inviter else "Inconnu")
        await ctx.send(embed=embed)
    except:
        await ctx.send(embed=embed_error("Invitation invalide ou expirée."))

@bot.command(name="userhistory")
@is_mod()
async def userhistory(ctx, member: discord.Member):
    warns = warnings_db[ctx.guild.id][member.id]
    embed = embed_info(f"Historique de {member}")
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Avertissements", value=str(len(warns)))
    embed.add_field(name="En timeout", value="✅" if member.is_timed_out() else "❌")
    if warns:
        embed.add_field(name="Derniers warns", value="\n".join([f"• {w['reason']}" for w in warns[-5:]]), inline=False)
    await ctx.send(embed=embed)

@bot.command(name="config")
@is_admin()
async def config_cmd(ctx):
    gd = get_guild_data(ctx.guild.id)
    log_ch = f"<#{gd['log_channel']}>" if gd.get("log_channel") else "Non défini"
    welcome_ch = f"<#{gd['welcome_channel']}>" if gd.get("welcome_channel") else "Non défini"
    bye_ch = f"<#{gd['goodbye_channel']}>" if gd.get("goodbye_channel") else "Non défini"
    ticket_cat = f"<#{gd['ticket_category']}>" if gd.get("ticket_category") else "Non défini"
    ticket_role = f"<@&{gd['ticket_support_role']}>" if gd.get("ticket_support_role") else "Non défini"
    embed = embed_info("⚙️ Configuration du serveur")
    embed.add_field(name="Logs", value=log_ch)
    embed.add_field(name="Bienvenue", value=welcome_ch)
    embed.add_field(name="Au revoir", value=bye_ch)
    embed.add_field(name="Catégorie tickets", value=ticket_cat)
    embed.add_field(name="Rôle support", value=ticket_role)
    embed.add_field(name="Anti-raid", value="✅" if gd.get("antiraid") else "❌")
    await ctx.send(embed=embed)

@bot.command(name="reload")
@is_admin()
async def reload_cmd(ctx):
    global data
    data = load_data()
    await ctx.send(embed=embed_success("Données rechargées depuis le fichier."))

@bot.command(name="save")
@is_admin()
async def save_cmd(ctx):
    save_data(data)
    await ctx.send(embed=embed_success("Données sauvegardées."))

# ─── DÉMARRAGE ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if not TOKEN:
        print("❌ DISCORD_TOKEN manquant ! Ajoute-le dans le fichier .env ou les secrets.")
    else:
        bot.run(TOKEN)
