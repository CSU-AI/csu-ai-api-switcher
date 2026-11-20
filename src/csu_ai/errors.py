"""One exception type for problems we want to show the student as plain text."""


class CsuAiError(Exception):
    """An expected failure. The message is printed to stderr as-is.

    Messages must never contain tokens. Build them from fixed text, file paths
    and error codes only.
    """
