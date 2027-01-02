# ruff: noqa: E722, ERA001, F821, F841, SIM105

import contextlib
from contextlib import suppress


def placeholder_returns(path: str) -> object:
    try:
        return read(path)
    # ruleid: orchestra.fail-loud-except
    except KeyError:
        return None
    # ruleid: orchestra.fail-loud-except
    except OSError as error:
        return {}
    # ruleid: orchestra.fail-loud-except
    except ValueError:
        return []
    # ruleid: orchestra.fail-loud-except
    except TypeError:
        return ()
    # ruleid: orchestra.fail-loud-except
    except IndexError:
        return ""
    # ruleid: orchestra.fail-loud-except
    except AttributeError:
        return 0
    # ruleid: orchestra.fail-loud-except
    except ImportError:
        return False


def default_returns(path: str) -> object:
    try:
        return read(path)
    # ruleid: orchestra.fail-loud-except
    except KeyError:
        return DEFAULT_TIMES
    # ruleid: orchestra.fail-loud-except
    except OSError:
        return self.fallback
    # ruleid: orchestra.fail-loud-except
    except ValueError:
        return TestTimes({}, {})
    # ruleid: orchestra.fail-loud-except
    except TypeError:
        return set()
    # ruleid: orchestra.fail-loud-except
    except IndexError:
        return [], [], None


def nothing_but_control_flow(paths: list[str]) -> None:
    for path in paths:
        try:
            read(path)
        # ruleid: orchestra.fail-loud-except
        except (
            OSError,
            ValueError,
        ) as error:
            continue
    try:
        read(paths[0])
    # ruleid: orchestra.fail-loud-except
    except OSError:
        # the reason is not a suppression
        pass
    try:
        read(paths[0])
    # ruleid: orchestra.fail-loud-except
    except:
        return
    finally:
        close()


def suppressed_without_handling(path: str) -> None:
    # ruleid: orchestra.fail-loud-suppress
    with contextlib.suppress(OSError):
        read(path)
    # ruleid: orchestra.fail-loud-suppress
    with suppress(ValueError):
        read(path)


def surfaced_failures(path: str, paths: list[str]) -> object:
    try:
        return read(path)
    # ok: orchestra.fail-loud-except
    except KeyError as error:
        raise ReadError(path) from error
    # ok: orchestra.fail-loud-except
    except OSError as error:
        log(error)
        return None
    # ok: orchestra.fail-loud-except
    except ValueError as error:
        return (), f"cannot read {path}: {error}"
    # ok: orchestra.fail-loud-except
    except TypeError:
        return Unreadable(path)
    # ok: orchestra.fail-loud-except
    except IndexError:
        return None if path else read(path)
    # ok: orchestra.fail-loud-except
    except AttributeError:
        return True
    for item in paths:
        try:
            read(item)
        # ok: orchestra.fail-loud-except
        except OSError as error:
            failures.append(error)
            continue


def reasoned_suppression(path: str) -> object:
    try:
        return read(path)
    # ok: orchestra.fail-loud-except
    except FileNotFoundError:  # nosemgrep: orchestra.fail-loud-except -- absent means empty
        return None
