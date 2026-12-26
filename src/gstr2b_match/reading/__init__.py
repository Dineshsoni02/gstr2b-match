"""Reads the files of the accountant. Everything that arrives here is untrusted input."""


class UnreadableFileError(ValueError):
    """The message tells the accountant what is wrong with the file and what to do."""
