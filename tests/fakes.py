"""Fake Discord objects used across the test suite. No network, no real discord.py."""


class FakePerms:
    def __init__(self, administrator=False, manage_guild=False):
        self.administrator = administrator
        self.manage_guild = manage_guild


class FakeUser:
    def __init__(self, id=1, bot=False):
        self.id = id
        self.bot = bot

    def __str__(self):
        return f"user{self.id}"


class FakeMember(FakeUser):
    def __init__(self, id=1, bot=False, admin=False, manage_guild=False):
        super().__init__(id, bot)
        self.guild_permissions = FakePerms(admin, manage_guild)


class FakeAttachment:
    def __init__(self, content_type="image/png", data=b"\x89PNG", filename="x.png", fail=False):
        self.content_type = content_type
        self._data = data
        self.filename = filename
        self._fail = fail

    async def read(self):
        if self._fail:
            raise RuntimeError("read failed")
        return self._data


class _Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeChannel:
    def __init__(self, id=100):
        self.id = id
        self.sent = []
        self._messages = {}

    async def send(self, content):
        self.sent.append(content)

    async def fetch_message(self, mid):
        return self._messages[mid]

    def typing(self):
        return _Typing()


class FakeReference:
    def __init__(self, message_id=None, channel_id=None, resolved=None):
        self.message_id = message_id
        self.channel_id = channel_id
        self.resolved = resolved


class FakeReaction:
    def __init__(self, emoji, message):
        self.emoji = emoji
        self.message = message


class FakeMessage:
    def __init__(self, content="", id=1, author=None, channel=None,
                 reference=None, attachments=None, message_snapshots=None):
        self.content = content
        self.id = id
        self.author = author if author is not None else FakeUser()
        self.channel = channel if channel is not None else FakeChannel()
        self.reference = reference
        self.attachments = attachments or []
        self.message_snapshots = message_snapshots or []
        self.replies = []          # [(content, view), ...]
        self.reactions_added = []
        self.deleted = False
        self.edits = []

    async def reply(self, content, mention_author=False, view=None):
        self.replies.append((content, view))
        return FakeMessage(content=content, channel=self.channel)

    async def add_reaction(self, emoji):
        self.reactions_added.append(emoji)

    async def delete(self):
        self.deleted = True

    async def edit(self, content=None, view=None):
        self.edits.append((content, view))


class FakeBot:
    def __init__(self, channels=None):
        self._channels = channels or {}

    def get_channel(self, cid):
        return self._channels.get(cid)

    async def fetch_channel(self, cid):
        return self._channels[cid]
