# Client for the DICT protocol (RFC2229)
#
# Copyright (C) 2002 John Goerzen
#
#    This program is free software; you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation; either version 2 of the License, or
#    (at your option) any later version.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with this program; if not, write to the Free Software
#    Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA

import re
import socket

version = "1.0"


def dequote(text):
    """Remove single or double quotes from the start and end of a string and return the result."""
    quotechars = "'\""
    while text and text[0] in quotechars:
        text = text[1:]
    while text and text[-1] in quotechars:
        text = text[:-1]
    return text


def enquote(text):
    """Put a string in double quotes, properly escaping any existing double quotes with a backslash."""
    return '"' + text.replace('"', '\\"') + '"'


class Connection:
    """Establish a connection to a DICT database server.

    Instantiating takes optional arguments: a hostname (string, default 'localhost'),
    a port (int, default 2628 per RFC 2229), and a timeout (optional float in seconds).
    """

    def __init__(self, hostname="localhost", port=2628, timeout=None):
        self.sock = socket.create_connection((hostname, port), timeout=timeout)
        self.rfile = self.sock.makefile("r", encoding="utf-8", errors="replace")
        self.wfile = self.sock.makefile("wb", buffering=0)
        try:
            self.saveconnectioninfo()
        except Exception:
            self.close()
            raise

    def close(self):
        """Close the connection to the DICT server."""
        for resource in (self.wfile, self.rfile, self.sock):
            if resource is not None:
                try:
                    resource.close()
                except OSError:
                    pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    def getresultcode(self):
        """Read a response status line and return [int_code, text]."""
        raw_line = self.rfile.readline()
        if not raw_line:
            raise EOFError("Connection closed unexpectedly by DICT server")
        line = raw_line.strip()
        parts = line.split(" ", 1)
        code = int(parts[0])
        text = parts[1] if len(parts) > 1 else ""
        return [code, text]

    def get200result(self):
        """Expect a single 200-class status line and return [int_code, remainder_text]."""
        code, text = self.getresultcode()
        if code < 200 or code >= 300:
            raise Exception(f"Got '{code}' when 200-class response expected")
        return [code, text]

    def get100block(self):
        """Read a dot-terminated multi-line text block without status codes."""
        data = []
        while True:
            raw_line = self.rfile.readline()
            if not raw_line:
                break
            line = raw_line.strip()
            if line == ".":
                break
            if line.startswith(".."):
                line = line[1:]
            data.append(line)
        return "\n".join(data)

    def get100result(self):
        """Read a 100-class multi-line response terminated by a period and a 200-class status code.

        Returns [initial_code, [body_lines], final_code].
        """
        code, _ = self.getresultcode()
        if code < 100 or code >= 200:
            raise Exception(f"Got '{code}' when 100-class response expected")

        body = self.get100block()
        bodylines = body.split("\n") if body else []

        code2 = self.get200result()[0]
        return [code, bodylines, code2]

    def get100dict(self):
        """Read a 100-class response formatted as key/description lines into a dict."""
        result = {}
        for line in self.get100result()[1]:
            key, val = line.split(" ", 1)
            result[key] = dequote(val)
        return result

    def saveconnectioninfo(self):
        """Handle the initial server greeting and store capabilities and message ID."""
        code, greeting = self.get200result()
        if code != 220:
            raise Exception(f"Expected 220 greeting, got {code}")
        match = re.search(r"<(.*)> (<.*>)$", greeting)
        if match is None:
            raise ValueError(f"Unexpected DICT server greeting: {greeting!r}")
        capstr, msgid = match.groups()
        self.capabilities = capstr.split(".") if capstr else []
        self.messageid = msgid

    def getcapabilities(self):
        """Return a list of the capabilities advertised by the server."""
        return self.capabilities

    def getmessageid(self):
        """Return the message id, including angle brackets."""
        return self.messageid

    def getdbdescs(self):
        """Return a dict mapping available database names to their descriptions."""
        if hasattr(self, "dbdescs"):
            return self.dbdescs

        self.sendcommand("SHOW DB")
        self.dbdescs = self.get100dict()
        return self.dbdescs

    def getstratdescs(self):
        """Return a dict mapping available strategy names to their descriptions."""
        if hasattr(self, "stratdescs"):
            return self.stratdescs

        self.sendcommand("SHOW STRAT")
        self.stratdescs = self.get100dict()
        return self.stratdescs

    def getdbobj(self, dbname):
        """Return a Database object for dbname without generating network traffic.

        Requires getdbdescs() to have been called first for non-wildcard databases.
        """
        if not hasattr(self, "dbobjs"):
            self.dbobjs = {}

        if dbname in self.dbobjs:
            return self.dbobjs[dbname]

        # Use self.dbdescs explicitly so this call does not generate network traffic.
        if dbname not in ("*", "!") and dbname not in self.dbdescs:
            raise Exception(f"Invalid database name '{dbname}'")

        self.dbobjs[dbname] = Database(self, dbname)
        return self.dbobjs[dbname]

    def sendcommand(self, command):
        """Send a command (without trailing newline) to the server."""
        self.wfile.write(command.encode("utf-8") + b"\r\n")

    def define(self, database, word):
        """Return a list of Definition objects for each matching definition.

        Parameters are the database name ('*' for all databases, '!' for first
        matching database, or a specific database name) and the word to look up.
        Returns an empty list if there are no matches.
        """
        self.getdbdescs()  # Prime the cache

        if database not in ("*", "!") and database not in self.getdbdescs():
            raise Exception(f"Invalid database '{database}' specified")

        self.sendcommand(f"DEFINE {enquote(database)} {enquote(word)}")
        code = self.getresultcode()[0]

        retval = []

        if code == 552:
            # No definitions.
            return []
        if code != 150:
            raise Exception(f"Unknown code {code}")

        while True:
            code, text = self.getresultcode()
            if code != 151:
                break

            match = re.search(r'^"(.+)" (\S+)', text)
            if match is None:
                raise ValueError(f"Unexpected definition header: {text!r}")
            resultword, resultdb = match.groups()
            defstr = self.get100block()
            retval.append(Definition(self, self.getdbobj(resultdb), resultword, defstr))
        return retval

    def match(self, database, strategy, word):
        """Return a list of Definition objects matching a pattern in a database.

        Arguments are database name ('*', '!', or a specific database),
        strategy (see getstratdescs()), and the pattern/word to look for.
        Returns an empty list if there is no match.
        """
        self.getstratdescs()  # Prime the cache
        self.getdbdescs()  # Prime the cache
        if strategy not in self.getstratdescs():
            raise Exception(f"Invalid strategy '{strategy}'")
        if database not in ("*", "!") and database not in self.getdbdescs():
            raise Exception(f"Invalid database name '{database}'")

        self.sendcommand(f"MATCH {enquote(database)} {enquote(strategy)} {enquote(word)}")
        code = self.getresultcode()[0]
        if code == 552:
            # No matches.
            return []
        if code != 152:
            raise Exception(f"Unexpected code {code}")

        retval = []

        body = self.get100block()
        if body:
            for matchline in body.split("\n"):
                matchdict, matchword = matchline.split(" ", 1)
                retval.append(Definition(self, self.getdbobj(matchdict), dequote(matchword)))
        end_code = self.getresultcode()[0]
        if end_code != 250:
            raise Exception(f"Unexpected end-of-list code {end_code}")
        return retval


class Database:
    """An object corresponding to a particular database on a DICT server."""

    def __init__(self, dictconn, dbname):
        """Initialize with a Connection object and a database name."""
        self.conn = dictconn
        self.name = dbname

    def getname(self):
        """Return the short name for this database."""
        return self.name

    def getdescription(self):
        if hasattr(self, "description"):
            return self.description
        if self.getname() == "*":
            self.description = "All Databases"
        elif self.getname() == "!":
            self.description = "First matching database"
        else:
            self.description = self.conn.getdbdescs()[self.getname()]
        return self.description

    def getinfo(self):
        """Return a string of info describing this database."""
        if hasattr(self, "info"):
            return self.info

        if self.getname() == "*":
            self.info = "This special database will search all databases on the system."
        elif self.getname() == "!":
            self.info = "This special database will return matches from the first matching database."
        else:
            self.conn.sendcommand(f"SHOW INFO {self.name}")
            self.info = "\n".join(self.conn.get100result()[1])
        return self.info

    def define(self, word):
        """Get a definition from within this database."""
        return self.conn.define(self.getname(), word)

    def match(self, strategy, word):
        """Get matches from within this database."""
        return self.conn.match(self.getname(), strategy, word)


class Definition:
    """An object corresponding to a single definition."""

    def __init__(self, dictconn, db, word, defstr=None):
        """Instantiate with a Connection, a Database (not '*' or '!'), a word, and optional definition string."""
        self.conn = dictconn
        self.db = db
        self.word = word
        self.defstr = defstr

    def getdb(self):
        """Return the Database object corresponding to this definition."""
        return self.db

    def getdefstr(self):
        """Return the definition text, fetching it lazily if not already present."""
        if self.defstr is None:
            self.defstr = self.conn.define(self.getdb().getname(), self.word)[0].getdefstr()
        return self.defstr

    def getword(self):
        """Return the word this object describes."""
        return self.word
