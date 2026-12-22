import importlib.metadata
import importlib.util
import io
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from errbot.utils import entry_point_plugins, find_roots

from dictbot import BeerBot, DictBot
from dictbot.dictclient import Connection, Database, Definition, dequote, enquote

pytest_plugins = ["errbot.backends.test"]


class _RecordingBytesIO(io.BytesIO):
    def __init__(self):
        super().__init__()
        self.recorded = b""

    def close(self):
        if not self.closed:
            self.recorded = self.getvalue()
        super().close()


class FakeDictSocket:
    """In-memory socket stand-in for deterministic offline DICT protocol tests."""

    def __init__(self, server_lines):
        self._rfile = io.StringIO("\r\n".join(server_lines) + "\r\n")
        self._wfile = _RecordingBytesIO()
        self.closed = False

    def makefile(self, mode="r", *args, **kwargs):
        if "w" in mode:
            return self._wfile
        return self._rfile

    def close(self):
        self.closed = True

    @property
    def sent_commands(self):
        raw = self._wfile.recorded if self._wfile.closed else self._wfile.getvalue()
        return raw.decode("utf-8").splitlines()


class TestPackaging:
    def test_entry_points_registered(self):
        eps = importlib.metadata.entry_points(group="errbot.plugins")
        ep_map = {ep.name: ep for ep in eps}
        assert "dictbot" in ep_map
        assert "beerbot" in ep_map

        assert ep_map["dictbot"].load() is DictBot
        assert ep_map["beerbot"].load() is BeerBot

    def test_entry_point_discovers_plug_files(self):
        paths = entry_point_plugins("errbot.plugins")
        dictbot_plugs = [Path(p) / "dictbot.plug" for p in paths if (Path(p) / "dictbot.plug").exists()]
        beerbot_plugs = [Path(p) / "beerbot.plug" for p in paths if (Path(p) / "beerbot.plug").exists()]
        assert dictbot_plugs, "Expected dictbot.plug to be discoverable via errbot.plugins entry point"
        assert beerbot_plugs, "Expected beerbot.plug to be discoverable via errbot.plugins entry point"

    def test_repo_root_discovers_plug_files(self):
        repo_root = Path(__file__).resolve().parent.parent
        roots = find_roots(str(repo_root))
        expected = str(repo_root / "src" / "dictbot")
        assert expected in roots
        assert (Path(expected) / "dictbot.plug").exists()
        assert (Path(expected) / "beerbot.plug").exists()

    def test_dual_mode_dictclient_import(self):
        repo_root = Path(__file__).resolve().parent.parent
        plugin_dir = repo_root / "src" / "dictbot"
        dictbot_file = plugin_dir / "dictBot.py"

        # Simulate loading dictBot.py from a flat plugin directory without the installed dictbot package.
        orig_path = list(sys.path)
        saved_modules = {k: sys.modules.pop(k) for k in list(sys.modules) if k == "dictbot" or k.startswith("dictbot.")}
        saved_flat = sys.modules.pop("dictclient", None)
        try:
            sys.path.insert(0, str(plugin_dir))
            with patch.dict(sys.modules, {"dictbot": None, "dictbot.dictclient": None}):
                spec = importlib.util.spec_from_file_location("flat_dictBot_test", dictbot_file)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                assert module.Connection.__name__ == "Connection"
                assert module.Database.__name__ == "Database"
                assert module.Connection.__module__ == "dictclient"
        finally:
            sys.path[:] = orig_path
            sys.modules.pop("flat_dictBot_test", None)
            sys.modules.pop("dictclient", None)
            if saved_flat is not None:
                sys.modules["dictclient"] = saved_flat
            sys.modules.update(saved_modules)


class TestDictClient:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ('"hello"', "hello"),
            ("'hello'", "hello"),
            ("\"'hello'\"", "hello"),
            ("plain", "plain"),
            ("", ""),
        ],
    )
    def test_dequote(self, raw, expected):
        assert dequote(raw) == expected

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("hello", '"hello"'),
            ('say "hi"', '"say \\"hi\\""'),
            ("", '""'),
        ],
    )
    def test_enquote(self, raw, expected):
        assert enquote(raw) == expected

    def test_connection_greeting_and_context_manager(self):
        fake_sock = FakeDictSocket(["220 dict.org dictd 1.12.1 <auth.mime> <12345@dict.org>"])
        with patch("socket.create_connection", return_value=fake_sock) as mock_connect:
            with Connection("dict.org", 2628, timeout=5) as conn:
                assert conn.getcapabilities() == ["auth", "mime"]
                assert conn.getmessageid() == "<12345@dict.org>"

        mock_connect.assert_called_once_with(("dict.org", 2628), timeout=5)
        assert fake_sock.closed is True

    def test_connection_invalid_greeting_closes_socket(self):
        fake_sock = FakeDictSocket(["500 service unavailable"])
        with patch("socket.create_connection", return_value=fake_sock):
            with pytest.raises(Exception, match="200-class"):
                Connection("dict.org")
        assert fake_sock.closed is True

    def test_db_descriptions_info_and_define(self):
        lines = [
            "220 dict.org dictd <mime> <1@dict.org>",
            "110 2 databases present",
            'english "English Dictionary"',
            'wn "WordNet (r) 3.0"',
            ".",
            "250 ok",
            "150 2 definitions retrieved",
            '151 "human" wn "WordNet (r) 3.0"',
            "humanus: relating to humans.",
            "..dot-stuffed line",
            ".",
            '151 "human" english "English Dictionary"',
            "A member of Homo sapiens.",
            ".",
            "250 ok",
            "112 information for wn",
            "WordNet database info line 1",
            "WordNet database info line 2",
            ".",
            "250 ok",
        ]
        fake_sock = FakeDictSocket(lines)
        with patch("socket.create_connection", return_value=fake_sock):
            with Connection("dict.org") as conn:
                dbs = conn.getdbdescs()
                assert dbs == {"english": "English Dictionary", "wn": "WordNet (r) 3.0"}
                # Second call uses cache without sending another SHOW DB
                assert conn.getdbdescs() is dbs

                english_db = Database(conn, "english")
                assert english_db.getdescription() == "English Dictionary"
                assert Database(conn, "*").getdescription() == "All Databases"
                assert Database(conn, "!").getdescription() == "First matching database"
                assert "search all databases" in Database(conn, "*").getinfo()
                assert "first matching database" in Database(conn, "!").getinfo()

                defs = english_db.define("human")
                assert len(defs) == 2
                assert defs[0].getword() == "human"
                assert defs[0].getdb().getname() == "wn"
                assert defs[0].getdefstr() == "humanus: relating to humans.\n.dot-stuffed line"
                assert defs[1].getdefstr() == "A member of Homo sapiens."

                wn_db = conn.getdbobj("wn")
                assert wn_db.getinfo() == "WordNet database info line 1\nWordNet database info line 2"

                with pytest.raises(Exception, match="Invalid database"):
                    conn.getdbobj("nonexistent")

        assert fake_sock.sent_commands == [
            "SHOW DB",
            'DEFINE "english" "human"',
            "SHOW INFO wn",
        ]

    def test_define_no_match(self):
        lines = [
            "220 dict.org dictd <mime> <1@dict.org>",
            "110 1 databases present",
            'english "English Dictionary"',
            ".",
            "250 ok",
            "552 no match",
        ]
        fake_sock = FakeDictSocket(lines)
        with patch("socket.create_connection", return_value=fake_sock):
            with Connection("dict.org") as conn:
                assert conn.define("english", "nonexistentword") == []

    def test_match_and_lazy_definition(self):
        lines = [
            "220 dict.org dictd <mime> <1@dict.org>",
            "111 1 strategies present",
            'prefix "Match prefixes"',
            ".",
            "250 ok",
            "110 1 databases present",
            'english "English Dictionary"',
            ".",
            "250 ok",
            "152 1 matches found",
            'english "catnip"',
            ".",
            "250 ok",
            "150 1 definitions retrieved",
            '151 "catnip" english "English Dictionary"',
            "An aromatic herb.",
            ".",
            "250 ok",
        ]
        fake_sock = FakeDictSocket(lines)
        with patch("socket.create_connection", return_value=fake_sock):
            with Connection("dict.org") as conn:
                matches = Database(conn, "english").match("prefix", "cat")
                assert len(matches) == 1
                assert matches[0].getword() == "catnip"
                # Lazy fetch via Definition.getdefstr()
                assert matches[0].getdefstr() == "An aromatic herb."

    def test_match_no_match_and_errors(self):
        lines = [
            "220 dict.org dictd <mime> <1@dict.org>",
            "111 1 strategies present",
            'exact "Match headwords exactly"',
            ".",
            "250 ok",
            "110 1 databases present",
            'english "English Dictionary"',
            ".",
            "250 ok",
            "552 no match",
        ]
        fake_sock = FakeDictSocket(lines)
        with patch("socket.create_connection", return_value=fake_sock):
            with Connection("dict.org") as conn:
                assert conn.match("english", "exact", "zzz") == []
                with pytest.raises(Exception, match="Invalid strategy"):
                    conn.match("english", "bogus", "zzz")
                with pytest.raises(Exception, match="Invalid database"):
                    conn.match("bogus", "exact", "zzz")

    def test_match_unexpected_end_code_reports_actual_code(self):
        lines = [
            "220 dict.org dictd <mime> <1@dict.org>",
            "111 1 strategies present",
            'exact "Match headwords exactly"',
            ".",
            "250 ok",
            "110 1 databases present",
            'english "English Dictionary"',
            ".",
            "250 ok",
            "152 1 matches found",
            'english "cat"',
            ".",
            "500 unexpected error",
        ]
        fake_sock = FakeDictSocket(lines)
        with patch("socket.create_connection", return_value=fake_sock):
            with Connection("dict.org") as conn:
                with pytest.raises(Exception, match="Unexpected end-of-list code 500"):
                    conn.match("english", "exact", "cat")


class TestDictBotCommands:
    def _plugin_module(self, testbot, name="DictBot"):
        plugin = testbot.bot.plugin_manager.plugins[name]
        return plugin, sys.modules[plugin.__class__.__module__]

    def test_both_plugins_load_and_activate(self, testbot):
        testbot.push_message("!status plugins")
        status = testbot.pop_message()
        assert "DictBot" in status
        assert "BeerBot" in status
        assert testbot.bot.plugin_manager.plugins["DictBot"].is_activated is True
        assert testbot.bot.plugin_manager.plugins["BeerBot"].is_activated is True

    @pytest.mark.parametrize("cmd", ["!define", "!define   "])
    def test_define_requires_word(self, testbot, cmd):
        testbot.push_message(cmd)
        assert testbot.pop_message() == "You need at least a word as parameter."

    def test_define_returns_definitions(self, testbot):
        _, mod = self._plugin_module(testbot)
        mock_conn = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        fake_def = Definition(mock_conn, Database(mock_conn, "english"), "human", "humanus: relating to humans.")
        mock_conn.define.return_value = [fake_def]

        with patch.object(mod, "Connection", return_value=mock_conn) as mock_cls:
            testbot.push_message("!define human")
            response = testbot.pop_message()

        mock_cls.assert_called_once_with("dict.org")
        mock_conn.define.assert_called_once_with("english", "human")
        assert "human: humanus: relating to humans." in response

    def test_define_not_found(self, testbot):
        _, mod = self._plugin_module(testbot)
        mock_conn = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.define.return_value = []

        with patch.object(mod, "Connection", return_value=mock_conn):
            testbot.push_message("!define xyzzy")
            response = testbot.pop_message()

        assert response == 'Sorry I cannot find any definition for "xyzzy"'

    @pytest.mark.parametrize("cmd", ["!battle", "!battle onlyone", "!battle  vs titi", "!battle toto vs "])
    def test_battle_invalid_syntax(self, testbot, cmd):
        testbot.push_message(cmd)
        assert testbot.pop_message() == "To start a battle write a query like !battle toto vs titi"

    def test_battle_left_wins(self, testbot):
        _, mod = self._plugin_module(testbot)
        responses = [
            io.BytesIO(json.dumps({"query": {"searchinfo": {"totalhits": 5000}}}).encode("utf-8")),
            io.BytesIO(json.dumps({"query": {"searchinfo": {"totalhits": 100}}}).encode("utf-8")),
        ]

        with patch.object(mod, "urlopen", side_effect=responses) as mock_urlopen, patch.object(mod, "sleep"):
            testbot.push_message("!battle toto vs titi")
            first = testbot.pop_message()
            second = testbot.pop_message()

        assert mock_urlopen.call_count == 2
        first_req = mock_urlopen.call_args_list[0].args[0]
        assert "en.wikipedia.org/w/api.php" in first_req.full_url
        assert "srsearch=toto" in first_req.full_url
        assert 'On the left "toto" gets 5000 points' in first
        assert '"titi" gets 100 points!' in second
        assert "WINNER IS *** toto ***" in second

    def test_battle_right_wins(self, testbot):
        _, mod = self._plugin_module(testbot)
        responses = [
            io.BytesIO(json.dumps({"query": {"searchinfo": {"totalhits": 42}}}).encode("utf-8")),
            io.BytesIO(json.dumps({"query": {"searchinfo": {"totalhits": 999}}}).encode("utf-8")),
        ]

        with patch.object(mod, "urlopen", side_effect=responses), patch.object(mod, "sleep"):
            testbot.push_message("!battle cats vs dogs")
            first = testbot.pop_message()
            second = testbot.pop_message()

        assert 'On the left "cats" gets 42 points' in first
        assert '"dogs" gets 999 points!' in second
        assert "WINNER IS *** dogs ***" in second

    def test_battle_tie(self, testbot):
        _, mod = self._plugin_module(testbot)
        responses = [
            io.BytesIO(json.dumps({"query": {"searchinfo": {"totalhits": 100}}}).encode("utf-8")),
            io.BytesIO(json.dumps({"query": {"searchinfo": {"totalhits": 100}}}).encode("utf-8")),
        ]

        with patch.object(mod, "urlopen", side_effect=responses), patch.object(mod, "sleep"):
            testbot.push_message("!battle foo vs bar")
            first = testbot.pop_message()
            second = testbot.pop_message()

        assert 'On the left "foo" gets 100 points' in first
        assert '"bar" gets 100 points!' in second
        assert "TIE" in second


class TestBeerBotCommands:
    def _plugin_module(self, testbot):
        plugin = testbot.bot.plugin_manager.plugins["BeerBot"]
        return plugin, sys.modules[plugin.__class__.__module__]

    @pytest.mark.parametrize("cmd", ["!beer", "!beer   "])
    def test_beer_requires_args(self, testbot, cmd):
        testbot.push_message(cmd)
        assert testbot.pop_message() == "What beer do you want me to search for ?"

    def test_beer_no_results(self, testbot):
        _, mod = self._plugin_module(testbot)
        fake_response = io.BytesIO(json.dumps({"hits": []}).encode("utf-8"))

        with patch.object(mod, "urlopen", return_value=fake_response):
            testbot.push_message("!beer nonexistentbeer")
            assert testbot.pop_message() == 'No beers found matching "nonexistentbeer".'

    def test_beer_search_results(self, testbot):
        _, mod = self._plugin_module(testbot)
        payload = {
            "hits": [
                {
                    "code": "0083783375251",
                    "product_name": "Pale Ale",
                    "brands": ["xx:Sierra Nevada"],
                    "quantity": "355 ml",
                    "generic_name": "Crisp and citrusy.",
                    "image_front_url": "https://images.openfoodfacts.org/example-front.jpg",
                    "image_url": "https://images.openfoodfacts.org/example.jpg",
                },
                {
                    "code": "5000213018958",
                    "product_name": "Guinness Extra Stout",
                    "brands": ["xx:Guinness"],
                    "ingredients_text": "Water, malted barley, roasted barley, hops, yeast.",
                    "image_front_small_url": "https://images.openfoodfacts.org/stout-small.jpg",
                },
            ]
        }
        fake_response = io.BytesIO(json.dumps(payload).encode("utf-8"))

        with patch.object(mod, "urlopen", return_value=fake_response) as mock_urlopen:
            testbot.push_message("!beer pale ale")
            messages = [testbot.pop_message() for _ in range(5)]

        mock_urlopen.assert_called_once()
        req = mock_urlopen.call_args.args[0]
        assert req.full_url.startswith("https://search.openfoodfacts.org/search?")
        assert "en%3Abeers" in req.full_url
        assert "pale+ale" in req.full_url
        assert messages[0] == "https://images.openfoodfacts.org/example-front.jpg"
        assert "Pale Ale (Sierra Nevada) [355 ml]" in messages[1]
        assert "Crisp and citrusy." in messages[1]
        assert "https://world.openfoodfacts.org/product/0083783375251" in messages[1]
        assert messages[2] == "https://images.openfoodfacts.org/stout-small.jpg"
        assert "Guinness Extra Stout" in messages[3]
        assert "(Guinness)" not in messages[3]
        assert "Water, malted barley" in messages[3]
        assert messages[4] == "/me is looking for your beer"
