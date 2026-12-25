"""The shape of the Architecture page's content."""

from typing import Literal

from pydantic import BaseModel

# built: works today. partial: works with a limit the note names. planned: decided on, no code yet.
# not_built: no code, and no decision to build it.
Status = Literal["built", "partial", "planned", "not_built"]


class Connection(BaseModel):
    to: str  # another component's id
    how: str


class Explained(BaseModel):
    """What the page tells about anything that can be selected."""
    id: str
    name: str
    tagline: str  # the few words in the diagram
    status: Status
    what: str
    why: str
    how: list[str]
    receives: str
    produces: str
    files: list[str]  # from the repository's root


class Component(Explained):
    connections: list[Connection]


class Step(Explained):
    example: str  # what this step does to the flow's one example


class Safeguard(BaseModel):
    problem: str
    handling: str


class Feature(BaseModel):
    name: str
    status: Status
    note: str


class Grid(BaseModel):
    """A small table. The first cell of a row names it."""
    title: str
    columns: list[str]
    rows: list[list[str]]


class Folder(BaseModel):
    """A folder or file of an example tree, listed top to bottom."""
    depth: int
    name: str  # a folder's ends with /
    note: str = ""


class FolderGuide(BaseModel):
    title: str
    intro: str
    tree: list[Folder]
    lines: list[str]


class Flow(BaseModel):
    """A section that explains a process step by step."""
    id: str
    name: str
    intro: str
    steps: list[Step]
    safeguards: list[Safeguard]
    folders: FolderGuide | None = None
    grids: list[Grid] = []
    features: list[Feature] = []  # what is missing or limited


class Layer(BaseModel):
    """One row of the diagram, top to bottom."""
    name: str
    components: list[Component]


class Overview(BaseModel):
    summary: list[str]
    layers: list[Layer]
    outside: list[str]  # what is sent to services outside our server
    features: list[Feature]


class TableColumn(BaseModel):
    name: str
    note: str


class TableLink(BaseModel):
    to: str  # another table's name
    kind: Literal["foreign_key", "same_value"]  # enforced by PostgreSQL, or only kept equal by the app
    how: str


class Table(BaseModel):
    name: str
    tagline: str
    what: str
    why: str
    columns: list[TableColumn]  # the ones worth knowing, not all
    links: list[TableLink]
    written_by: str
    read_by: str
    files: list[str]


class TableGroup(BaseModel):
    """Tables that belong together, each linked to the next."""
    name: str
    tables: list[Table]


class Notes(BaseModel):
    title: str
    lines: list[str]


class Database(BaseModel):
    intro: str
    groups: list[TableGroup]
    notes: list[Notes]


class Section(BaseModel):
    """An entry of the page's menu: overview, a flow's id or database."""
    id: str
    name: str


class ArchitectureResponse(BaseModel):
    sections: list[Section]
    overview: Overview
    flows: list[Flow]
    database: Database
