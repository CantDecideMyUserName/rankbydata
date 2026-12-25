class StateError(ValueError):
    def __init__(self, message, raw=None):
        super().__init__(message)
        self.raw = raw
