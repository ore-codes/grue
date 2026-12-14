"""The game side of GRUE: a thin wrapper around a Jericho FrotzEnv.

Everything the agent can do to the world goes through `Game`, and every
action returns a `StepResult` that carries the signals we later attach to
Sentry spans: did the world change, did the score move, did the parser
reject the command, where is the player now.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import jericho

GAME_FILE = Path(__file__).parent / "games" / "Advent.z5"

# Replies that mean "the parser did not accept this", not "the action failed".
PARSER_REJECTIONS = [
    r"I don't know the word",
    r"I didn't understand",
    r"I don't understand",
    r"That's not a verb I recognise",
    r"You can't see any such thing",
    r"I only understood you as far as",
    r"You seem to want to talk to someone",
    r"I beg your pardon\?",
    r"There are none at all available",
    r"You can't use multiple objects with that verb",
    r"That doesn't make sense",
    r"What do you want to",  # the parser asking for a missing noun
]
_REJECT_RE = re.compile("|".join(PARSER_REJECTIONS), re.IGNORECASE)


def is_parser_rejection(text: str) -> bool:
    return bool(_REJECT_RE.search(text))


@dataclass
class StepResult:
    command: str
    observation: str
    score_before: int
    score_after: int
    moves: int
    location: str
    state_changed: bool
    parser_rejected: bool
    done: bool

    @property
    def score_delta(self) -> int:
        return self.score_after - self.score_before


DIRECTIONS = ["north", "south", "east", "west", "northeast", "northwest",
              "southeast", "southwest", "up", "down", "in", "out"]
_DIR_ALIASES = {"n": "north", "s": "south", "e": "east", "w": "west", "ne": "northeast",
                "nw": "northwest", "se": "southeast", "sw": "southwest", "u": "up", "d": "down",
                "enter": "in", "inside": "in", "exit": "out", "outside": "out", "leave": "out"}


def as_direction(command: str) -> str | None:
    """'go north', 'n' and 'north' all mean north. Anything else is not a direction."""
    words = command.lower().strip().split()
    if words[:1] == ["go"]:
        words = words[1:]
    if len(words) != 1:
        return None
    word = _DIR_ALIASES.get(words[0], words[0])
    return word if word in DIRECTIONS else None


@dataclass
class RoomMap:
    """Room graph built from observed location changes: room -> {command: room}.

    It also remembers every direction tried from each room, including the ones
    that went nowhere, so it can say which directions are still untried.
    """

    edges: dict = field(default_factory=dict)
    tried: dict = field(default_factory=dict)

    def record(self, before: str, command: str, after: str) -> None:
        direction = as_direction(command)
        if direction:
            self.tried.setdefault(before, set()).add(direction)
        if before != after:
            self.edges.setdefault(before, {})[command] = after

    def untried(self, room: str) -> list[str]:
        tried = self.tried.get(room, set())
        return [d for d in DIRECTIONS if d not in tried]

    def render(self, here: str | None = None) -> str:
        lines = []
        for room, exits in self.edges.items():
            taken = ", ".join(f"{cmd} -> {dest}" for cmd, dest in exits.items())
            lines.append(f"{room}: {taken}")
        if here is not None:
            lines.append(f"You are in: {here}. Directions not tried from here yet: "
                         + (", ".join(self.untried(here)) or "none"))
        return "\n".join(lines) or "No exits recorded yet."


class Game:
    def __init__(self, seed: int, game_file: Path = GAME_FILE):
        self.env = jericho.FrotzEnv(str(game_file), seed=seed)
        self.intro, info = self.env.reset()
        self.start_score = info["score"]  # Advent starts at 36, not 0
        self.max_score = self.env.get_max_score()
        self.done = False
        self.map = RoomMap()

    # -- read-only views -------------------------------------------------
    @property
    def score(self) -> int:
        return self.env.get_score()

    @property
    def moves(self) -> int:
        return self.env.get_moves()

    @property
    def location(self) -> str:
        loc = self.env.get_player_location()
        return loc.name if loc else "unknown"

    def peek(self, command: str) -> str:
        """Run a command, read the reply, then rewind the game.

        Used for `look` and `inventory` so checking your surroundings never
        costs a move or lets the dwarves catch up.
        """
        saved = self.env.get_state()
        observation, *_ = self.env.step(command)
        self.env.set_state(saved)
        return observation.strip()

    def valid_actions(self, limit: int = 40) -> list[str]:
        """Commands Jericho has checked will change the world from here.

        Used only by the grounded parser. Jericho tries candidate actions on
        saved copies of the state, so this does not cost a move.
        """
        try:
            return self.env.get_valid_actions()[:limit]
        except Exception:
            return []

    # -- the one call that changes the world -----------------------------
    def send(self, command: str) -> StepResult:
        score_before, loc_before = self.score, self.location
        hash_before = self.env.get_world_state_hash()

        observation, _reward, done, _info = self.env.step(command)

        loc_after = self.location
        self.map.record(loc_before, command, loc_after)
        self.done = done
        observation = observation.strip()
        return StepResult(
            command=command,
            observation=observation,
            score_before=score_before,
            score_after=self.score,
            moves=self.moves,
            location=loc_after,
            state_changed=self.env.get_world_state_hash() != hash_before,
            parser_rejected=is_parser_rejection(observation),
            done=done,
        )
