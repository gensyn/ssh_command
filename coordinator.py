"""Coordinator for the SSH Command integration.

The SshCommandCoordinator is the single owner of all SSH I/O for the
integration.  It encapsulates connection management and command execution
so that the service handler in __init__.py is a pure dispatcher.

Preferred HA pattern: coordinator (or "client") owns I/O; the service
handler validates input and delegates to this class.
"""

from __future__ import annotations

import logging
import socket
from errno import ENETUNREACH, EHOSTUNREACH
from pathlib import Path
from typing import Any
from asyncssh import (
    HostKeyNotVerifiable,
    KeyEncryptionError,
    KeyImportError,
    PermissionDenied,
    SSHKnownHosts,
    connect,
    read_known_hosts,
    read_private_key,
    DEFAULT_PORT,
)

from .const import CONF_CONNECTION_TIMEOUT
from homeassistant.const import CONF_USERNAME, CONF_PASSWORD, CONF_HOST, CONF_COMMAND, CONF_TIMEOUT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .const import (
    DOMAIN,
    CONF_KEY_FILE,
    CONF_PASSPHRASE,
    CONF_INPUT,
    CONF_CHECK_KNOWN_HOSTS,
    CONF_KNOWN_HOSTS,
    CONF_CLIENT_KEYS,
    CONF_CHECK,
    CONF_OUTPUT,
    CONF_ERROR,
    CONF_EXIT_STATUS,
    CONST_DEFAULT_TIMEOUT,
    CONF_PORT,
)

_LOGGER = logging.getLogger(__name__)


class SshCommandCoordinator:
    """Single owner of all SSH I/O for the SSH Command integration.

    Preferred HA pattern: coordinator owns I/O; the service handler in
    __init__.py validates input and delegates execution to this class.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the coordinator."""
        self.hass = hass

    async def async_execute(self, data: dict[str, Any]) -> dict[str, Any]:
        """Execute an SSH command and return stdout, stderr and exit status."""
        host = data.get(CONF_HOST)
        port = data.get(CONF_PORT, DEFAULT_PORT)
        username = data.get(CONF_USERNAME)
        password = data.get(CONF_PASSWORD)
        key_file = data.get(CONF_KEY_FILE)
        passphrase = data.get(CONF_PASSPHRASE)
        command = data.get(CONF_COMMAND)
        input_data = data.get(CONF_INPUT)
        check_known_hosts = data.get(CONF_CHECK_KNOWN_HOSTS, True)
        known_hosts = data.get(CONF_KNOWN_HOSTS)
        timeout = data.get(CONF_TIMEOUT, CONST_DEFAULT_TIMEOUT)

        if input_data:
            if await self.hass.async_add_executor_job(Path(input_data).exists):
                input_data = await self.hass.async_add_executor_job(Path(input_data).read_text)

        conn_kwargs = {
            CONF_HOST: host,
            CONF_PORT: port,
            CONF_USERNAME: username,
            CONF_PASSWORD: password,
            CONF_CLIENT_KEYS: key_file,
            CONF_KNOWN_HOSTS: await self._resolve_known_hosts(check_known_hosts, known_hosts),
            CONF_CONNECTION_TIMEOUT: timeout,
        }
        if passphrase is not None:
            conn_kwargs[CONF_PASSPHRASE] = passphrase

        run_kwargs: dict[str, Any] = {
            CONF_COMMAND: command,
            CONF_CHECK: False,
            CONF_TIMEOUT: timeout,
        }

        if input_data:
            run_kwargs[CONF_INPUT] = input_data

        try:
            if passphrase is not None:
                try:
                    await self.hass.async_add_executor_job(read_private_key, key_file)
                except (KeyEncryptionError, KeyImportError):
                    await self.hass.async_add_executor_job(
                        read_private_key, key_file, passphrase
                    )
                else:
                    raise ServiceValidationError(
                        "A passphrase was provided, but the key file is not encrypted.",
                        translation_domain=DOMAIN,
                        translation_key="passphrase_not_required",
                    )

            async with connect(**conn_kwargs) as conn:
                result = await conn.run(**run_kwargs)
        except HostKeyNotVerifiable as exc:
            _LOGGER.warning("Host key not verifiable for %s: %s", host, exc)
            raise ServiceValidationError(
                "The host key could not be verified.",
                translation_domain=DOMAIN,
                translation_key="host_key_not_verifiable",
            ) from exc
        except KeyEncryptionError as exc:
            _LOGGER.warning("Invalid passphrase for %s@%s: %s", username, host, exc)
            raise ServiceValidationError(
                "The key file passphrase is invalid.",
                translation_domain=DOMAIN,
                translation_key="invalid_key_passphrase",
            ) from exc
        except KeyImportError as exc:
            _LOGGER.warning("Invalid key file for %s@%s: %s", username, host, exc)
            raise ServiceValidationError(
                "The key file is not a valid private key. Maybe the file requires a password?",
                translation_domain=DOMAIN,
                translation_key="invalid_key_file",
            ) from exc
        except PermissionDenied as exc:
            _LOGGER.warning("SSH login failed for %s@%s: %s", username, host, exc)
            raise ServiceValidationError(
                "SSH login failed.",
                translation_domain=DOMAIN,
                translation_key="login_failed",
            ) from exc
        except ConnectionRefusedError as exc:
            _LOGGER.warning("Connection refused for %s@%s: %s", username, host, exc)
            raise ServiceValidationError(
                "Connection refused.",
                translation_domain=DOMAIN,
                translation_key="connection_refused",
            )
        except TimeoutError as exc:
            _LOGGER.warning("SSH operation on %s timed out: %s", host, exc)
            raise ServiceValidationError(
                "SSH operation timed out.",
                translation_domain=DOMAIN,
                translation_key="connection_timed_out",
            ) from exc
        except OSError as exc:
            if isinstance(exc, socket.gaierror) or exc.errno in (ENETUNREACH, EHOSTUNREACH):
                _LOGGER.warning("Host %s is not reachable: %s", host, exc)
                raise ServiceValidationError(
                    "Host is not reachable.",
                    translation_domain=DOMAIN,
                    translation_key="host_not_reachable",
                ) from exc
            raise

        return {
            CONF_OUTPUT: result.stdout,
            CONF_ERROR: result.stderr,
            CONF_EXIT_STATUS: result.exit_status,
        }

    async def _resolve_known_hosts(
        self, check_known_hosts: bool, known_hosts: str | None
    ) -> SSHKnownHosts | str | None:
        """Resolve the known_hosts value for the SSH connection."""
        if not check_known_hosts:
            return None
        if not known_hosts:
            known_hosts = str(Path("~", ".ssh", "known_hosts").expanduser())
        known_hosts_lines = [
            line.strip().split()
            for line in known_hosts.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if any(
            len(fields) >= 3
            and (
                fields[1].startswith(("ssh-", "ecdsa-", "sk-"))
                or (
                    fields[0] in ("@cert-authority", "@revoked")
                    and len(fields) >= 4
                    and fields[2].startswith(("ssh-", "ecdsa-", "sk-"))
                )
            )
            for fields in known_hosts_lines
        ):
            return SSHKnownHosts(known_hosts)
        try:
            known_hosts_file_exists = await self.hass.async_add_executor_job(
                Path(known_hosts).exists
            )
        except OSError:
            known_hosts_file_exists = False
        if known_hosts_file_exists:
            return await self.hass.async_add_executor_job(read_known_hosts, known_hosts)
        return known_hosts
