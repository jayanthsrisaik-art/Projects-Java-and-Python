from treeroll.events import Event, Fact

_line = [1]


def ev(node, parent, day, action="set"):
    _line[0] += 1
    return Event(node, parent, day, action, _line[0])


def fact(node, day, cents):
    return Fact(node, day, cents)
