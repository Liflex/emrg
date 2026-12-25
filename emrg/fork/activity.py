from uuid import uuid4


class Activity:
    """Single event loop admission. The controller queues new roots while draining."""

    def __init__(self):
        self.live = {}
        self.draining = False

    def enter(self,kind,parent=None):
        if parent is not None and parent not in self.live:
            raise ValueError("Expired parent")
        if self.draining and parent is None:
            raise ValueError("Draining")
        token = uuid4().hex
        self.live[token] = kind
        return token

    def leave(self,token):
        del self.live[token]

    def drain(self):
        self.draining = True
        return self.blockers()

    def blockers(self):
        return list(self.live)

    def resume(self):
        self.draining = False
