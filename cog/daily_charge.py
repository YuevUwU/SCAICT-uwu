# Future statements
from __future__ import annotations

# Standard imports
import datetime
import json
import os
import typing

# Third-party imports
import discord
import discord.ext.commands
import mysql.connector.cursor_cext

# Local imports
import cog.core.downtime
import cog.core.sql
import cog.core.sql_abstract_v2
from cog.core.sql_active_value import Set


def get_channels() -> dict[str, int]:
    """
    取得特殊用途頻道的清單，這裡會用來判斷是否在簽到頻道簽到，否則不予受理
    """

    with open(
        f"{os.getcwd()}/DataBase/server.config.json", "r", encoding="utf-8"
    ) as file:
        return json.load(file)["SCAICT-alpha"]["channel"]


@typing.final
class Charge(discord.ext.commands.Cog):
    class HasId(typing.Protocol):
        id: int

    def __init__(  # pyright: ignore[reportMissingSuperCall] # In official example, no super() call found.
        self, bot: discord.Bot
    ) -> None:
        """
        Parameters:
            bot (discord.Bot):
        """
        self.bot = bot

    async def restore_downtime_point(self) -> None:
        downtime_list = cog.core.downtime.get_downtime_list()
        unprocessed_downtime_list = list(
            filter(lambda x: not x.is_restored, downtime_list)
        )

        if not unprocessed_downtime_list:
            return

        earliest_downtime_start = min(
            unprocessed_downtime_list, key=lambda downtime: downtime.start
        ).start
        # TODO: now() or end but with some condition
        latest_downtime_end = datetime.datetime.now()

        charge_channel_id = get_channels()["everyDayCharge"]
        messages = await cog.core.downtime.get_history(
            self.bot,
            charge_channel_id,
            after=earliest_downtime_start,
            before=latest_downtime_end,
        )

        # TODO: cache the last_charged date
        # cached_change: UserDict = UserDict()
        with cog.core.sql.mysql_connection() as (connection, cursor):
            assert (
                connection.autocommit is False
            ), "Unsafe operation at restoring downtime point due to commit automatically."

            for message in messages:
                created_time: datetime.datetime = message.created_at.astimezone()
                author = message.author

                assert self.bot.user, "Bot was not logged in."

                if author.id == self.bot.user.id:
                    continue

                last_charge = self.get_last_charged(author, connection, cursor)
                already_charged = created_time.date() == last_charge.date()

                if already_charged:
                    continue

                if any(
                    message.created_at in downtime
                    for downtime in unprocessed_downtime_list
                ):
                    record = cog.core.sql_abstract_v2.UserRecord.from_sql_or_insert(
                        connection, cursor, author.id
                    )

                    patch = self.reward(
                        author,
                        last_charge,
                        created_time,
                        record.charge_combo,
                        record.point,
                        record.ticket,
                        cursor,
                        is_forgivable=True,
                    )

                    patch_ret = patch.upsert_to_sql(connection, cursor)
                    del patch
                    assert patch_ret is not None
                    new_record, _ = patch_ret

                    # TODO: See reward()
                    print(
                        f"{author.id},{author} Get {new_record.point - record.point} point and {new_record.ticket - record.ticket} by daily_charge {datetime.datetime.now()}"
                    )

                    # TODO: send the message together, or there may have problem about send but not modify
                    embed = self.embed_successful(
                        new_record.point, new_record.charge_combo, author
                    )
                    _ = await message.reply(embed=embed, silent=True)

                    connection.commit()
            # end loop
            # modify all "is_restored" of each data from datelist
            restored_downtime_list = [
                downtime.marked_as_restored() for downtime in downtime_list
            ]
            cog.core.downtime.write_downtime_list(restored_downtime_list)

        # commit and close the connection

    def embed_channel_error(self) -> discord.Embed:
        return (
            discord.Embed(color=0xFF0000)
            .set_thumbnail(url="https://http.cat/images/404.jpg")
            .add_field(name="這裡似乎沒有打雷…", value="  ⛱️", inline=False)
            .add_field(name="到「每日充電」頻道試試吧！", value="", inline=False)
        )

    def embed_already_charged(
        self, user: discord.User | discord.Member
    ) -> discord.Embed:
        embed = discord.Embed(color=0xFF0000)

        if user.avatar is not None:  # 預設頭像沒有這個
            _ = embed.set_thumbnail(url=str(user.avatar)).add_field(
                name="您夠電了，明天再來!", value="⚡⚡⚡🛐🛐🛐", inline=False
            )

        return embed

    def embed_successful(
        self, point: int, combo: int, user: discord.User | discord.Member
    ) -> discord.Embed:
        # 讀表符ID
        with open(
            f"{os.getcwd()}/DataBase/server.config.json", "r", encoding="utf-8"
        ) as file:
            stickers = json.load(file)["SCAICT-alpha"]["stickers"]

        embed = discord.Embed(
            title=f"{user.name}剛剛充電了！",
            description="",
            color=0x14E15C,
        )

        if user.avatar is not None:  # 預設頭像沒有這個
            _ = embed.set_thumbnail(url=str(user.avatar))

        _ = (
            embed.add_field(
                name="",
                value=f":battery:+5{stickers['zap']}= "
                + str(point)
                + f"{stickers['zap']}",
                inline=False,
            )
            .add_field(
                name="連續登入獎勵: " + str(combo) + "/" + str(combo + 7 - combo % 7),
                value="\n",
                inline=False,
            )
            .set_footer(text=f"{user.name}充電成功！")
        )

        return embed

    @staticmethod
    def is_forgivable(last_charge: datetime.datetime) -> bool:
        """
        Return if user cannot charge due to downtime

        For example, if downtime is from 2025-03-14 09:03:00 to 2025-04-11 21:00:00,
        return True for all users who have charged between 2025-03-13(yesterday) to 2025-03-14(downtime.start),
        if is_forgivable is True, you won't loss combo.
        but after next charge, is_forgivable will be False,
        because user will execute not at downtime, if downtime is correct

        TODO: implement by add a table column called `is_forgivable` to control

        Parameters:
            last_charge (datetime.datetime):

        Returns:
            bool:
        """

        downtime_list = cog.core.downtime.get_downtime_list()

        return any(
            downtime.start.date() - datetime.timedelta(days=1)
            <= last_charge.date()
            <= downtime.start.date()
            for downtime in downtime_list
        )

    @staticmethod
    def is_cross_day(
        last_charge: datetime.datetime, executed_at: datetime.datetime
    ) -> bool:
        """
        Parameters:
            last_charge (datetime.datetime):
            executed_at (datetime.datetime):

        Returns:
            bool:
        """

        assert executed_at >= last_charge

        return executed_at.date() - last_charge.date() > datetime.timedelta(days=1)

    @staticmethod
    def is_already_charged(
        last_charge: datetime.datetime, executed_at: datetime.datetime
    ) -> bool:
        """
        Parameters:
            last_charge (datetime.datetime):
            executed_at (datetime.datetime):

        Returns:
            bool:
        """

        assert executed_at >= last_charge

        return executed_at.date() == last_charge.date()

    # TODO: inherit a MySQLCursorAbstract to add method about these or consider to add self.cursor
    @staticmethod
    # pylint: disable-next = too-many-positional-arguments
    def reward(
        user: Charge.HasId,
        last_charge: datetime.datetime,
        executed_at: datetime.datetime,
        orig_combo: int,
        orig_point: int,
        orig_ticket: int,
        cursor: mysql.connector.cursor_cext.CMySQLCursor | None = None,
        is_forgivable: bool = False,
        testing: bool = False,
    ) -> cog.core.sql_abstract_v2.UserRecordPatch:
        uid = user.id

        patch = cog.core.sql_abstract_v2.UserRecordPatch.new_omitted(uid)

        combo = (
            1
            if not is_forgivable and Charge.is_cross_day(last_charge, executed_at)
            else orig_combo + 1
        )
        point = orig_point + 5

        ticket = orig_ticket

        if combo % 7 == 0:
            ticket += 4
            patch.ticket = Set(ticket)

        patch.last_charge = Set(executed_at)
        patch.charge_combo = Set(combo)
        patch.point = Set(point)

        return patch

    # TODO: inherit a MySQLCursorAbstract to add method about these or consider to add self.cursor
    def get_last_charged(
        self,
        user: Charge.HasId,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
    ) -> datetime.datetime:
        last_charge = cog.core.sql_abstract_v2.UserRecord.from_sql_or_insert(
            connection, cursor, user.id
        ).last_charge  # SQL回傳型態：<class 'datetime.date'>
        # strptime轉型後：<class 'datetime.datetime'>
        last_charge = datetime.datetime.strptime(str(last_charge), "%Y-%m-%d %H:%M:%S")

        return last_charge

    @discord.slash_command(name="charge", description="每日充電")
    async def charge(self, interaction: discord.Interaction) -> None:
        assert (
            interaction.user is not None
        ), "Interaction may be in PING interactions, so that interaction.user is invalid."
        assert (
            interaction.channel is not None
        ), "There are no channel returned from interation."

        if interaction.channel.id != get_channels()["everyDayCharge"]:
            embed = self.embed_channel_error()
            # 其他文案：這裡似乎離無線充電座太遠了，到「每日充電」頻道試試吧！ 待商議
            _ = await interaction.response.send_message(embed=embed, ephemeral=True)

            # End connection instead of return
            return

        with cog.core.sql.mysql_connection() as (connection, cursor):  # SQL 會話
            user = interaction.user

            # get now time and combo
            now = datetime.datetime.now().replace(microsecond=0)

            last_charge = self.get_last_charged(user, connection, cursor)
            already_charged = self.is_already_charged(last_charge, now)

            if already_charged:
                embed = self.embed_already_charged(user)
                _ = await interaction.response.send_message(embed=embed, ephemeral=True)

                return

            is_forgivable = self.is_forgivable(last_charge)

            record = cog.core.sql_abstract_v2.UserRecord.from_sql_or_insert(
                connection, cursor, user.id
            )

            patch = self.reward(
                user,
                last_charge,
                now,
                record.charge_combo,
                record.point,
                record.ticket,
                cursor,
                is_forgivable,
            )

            patch_ret = patch.upsert_to_sql(connection, cursor)
            del patch
            assert patch_ret is not None
            new_record, _ = patch_ret

            # 紀錄log
            # TODO: record both executed time and datetime.now() after logger is implemented
            # pylint: disable-next = line-too-long
            print(
                f"{user.id},{user} Get {new_record.point - record.point} point and {new_record.ticket - record.ticket} by daily_charge {datetime.datetime.now()}"
            )

            embed = self.embed_successful(
                new_record.point, new_record.charge_combo, user
            )
            _ = await interaction.response.send_message(embed=embed)


def setup(bot: discord.Bot) -> None:
    """
    Parameters:
        bot (discord.Bot):
    """

    bot.add_cog(Charge(bot))
