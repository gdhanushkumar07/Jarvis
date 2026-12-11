"""Robots groups, longest matching path, wildcard and end-of-path rules."""

import re
from urllib.parse import urlsplit


class Robots:
    def __init__(self, body, agent):
        groups = []
        agents = []
        rules = []
        directives = False
        for line in body.splitlines():
            field, sep, value = line.partition("#")[0].partition(":")
            if not sep:
                continue
            key, value = field.lower().strip(), value.strip()
            if key == "user-agent":
                if directives:
                    groups.append((agents, rules))
                    agents, rules, directives = [], [], False
                agents.append(value.lower())
            elif agents and key in {"allow", "disallow", "crawl-delay"}:
                directives = True
                if value:
                    rules.append((key, value))
        groups.append((agents, rules))
        token = agent.split("/", 1)[0].lower()
        specific = [rules for agents, rules in groups if token in agents]
        applicable = specific or [rules for agents, rules in groups if "*" in agents]
        self.paths = []
        self.delay = 0.0
        for group in applicable:
            for key, value in group:
                if key == "crawl-delay":
                    try:
                        delay = float(value)
                        if 0 <= delay < 86400:
                            self.delay = max(self.delay, delay)
                        elif delay >= 86400:
                            self.delay = delay
                    except ValueError:
                        pass
                    continue
                end = value.endswith("$")
                path = value[:-1] if end else value
                pattern = ".*".join(re.escape(part) for part in path.split("*"))
                self.paths.append(
                    (
                        len(path.replace("*", "")),
                        key == "allow",
                        re.compile("^" + pattern + ("$" if end else "")),
                    )
                )

    def permits(self, url):
        parsed = urlsplit(url)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        return max(
            ((n, allow) for n, allow, pattern in self.paths if pattern.match(path)),
            default=(0, True),
        )[1]
