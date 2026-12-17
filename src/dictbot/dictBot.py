import json
from time import sleep
from urllib.parse import quote
from urllib.request import Request, urlopen

from errbot import BotPlugin, botcmd

try:
    from .dictclient import Connection, Database
except ImportError:
    try:
        from dictbot.dictclient import Connection, Database
    except ImportError:
        from dictclient import Connection, Database

GOOGLE_WEB_URL = "https://ajax.googleapis.com/ajax/services/search/web?v=1.0&q=%s"


class DictBot(BotPlugin):
    @botcmd
    def define(self, mess, args):
        """Query dict.org for a definition.

        Example: !define cat
        It will find the english definition of 'cat'.
        """
        if not args or not args.strip():
            return "You need at least a word as parameter."
        word = args.strip()
        with Connection("dict.org") as conn:
            english = Database(conn, "english")
            definitions = english.define(word)
        if not definitions:
            return f'Sorry I cannot find any definition for "{word}"'
        return "\n\n".join(f"{definition.getword()}: {definition.getdefstr()}" for definition in definitions)

    def get_estimated_count(self, query):
        request = Request(GOOGLE_WEB_URL % quote(query), None, {"Referer": "http://www.gootz.net/"})
        with urlopen(request) as response:
            results = json.loads(response.read().decode("utf-8"))
        return int(results["responseData"]["cursor"]["estimatedResultCount"])

    @botcmd
    def battle(self, mess, args):
        """Shows you who wins between the two.

        Example: !battle toto vs titi
        """
        syntax = "To start a google battle write a query like !battle toto vs titi"
        if not args or " vs " not in args:
            return syntax
        left, right = (part.strip() for part in args.split(" vs ", 1))
        if not left or not right:
            return syntax
        left_result = self.get_estimated_count(left)
        self.send(
            mess.frm,
            f'On the left "{left}" gets {left_result} points .... and on the right ... ',
            in_reply_to=mess,
        )
        right_result = self.get_estimated_count(right)
        sleep(1)
        winner = left if left_result > right_result else right
        return f'"{right}" gets {right_result} points!\nthe WINNER IS *** {winner} *** !!'
