/** The generic title a saved connection carries until a real machine name is known. */
export const LOCAL_MACHINE_LABEL = 'This device'

/** What a machine's untitled `default` agent reads as when the machine has no real name. */
export const DEFAULT_AGENT_NAME = 'Hermes'

const SCHEME = /^[a-z][a-z0-9+.-]*:\/\//i
const IPV4 = /^\d{1,3}(?:\.\d{1,3}){3}$/
const HOST_PORT = /^[^\s/:]+:\d{1,5}$/
const IPV6 = /^[0-9a-f:]+(?:%[0-9a-z._-]+)?$/i

/**
 * Whether a machine label is a real name a person can read as an agent name, rather than the
 * generic local title or a raw address (IP, localhost, host:port). Such a name lets the machine's
 * untitled `default` agent read as "Spark" instead of "Hermes"; `"This device"` never does.
 */
export function isMachineDisplayName(label: null | string | undefined): boolean {
  const name = (label ?? '').trim()

  if (!name) {
    return false
  }

  const lowered = name.toLowerCase()

  if (
    lowered === LOCAL_MACHINE_LABEL.toLowerCase() ||
    lowered === 'hermes host' ||
    lowered === 'hermes machine' ||
    lowered === 'local' ||
    lowered === 'localhost'
  ) {
    return false
  }

  if (SCHEME.test(name) || IPV4.test(name) || HOST_PORT.test(name)) {
    return false
  }

  // Bracketed or bare IPv6, including an address with a zone suffix.
  if (name.startsWith('[') && name.includes(']')) {
    return false
  }

  return !(IPV6.test(name) && name.includes(':'))
}

/** The name an agent shows: the default profile reads as a real machine name ("Spark"), else
 *  "Hermes"; every other profile keeps its id. */
export function agentDisplayName(name: string, machineName?: null | string): string {
  if (name.trim().toLowerCase() !== 'default') {
    return name
  }

  return isMachineDisplayName(machineName) ? machineName!.trim() : DEFAULT_AGENT_NAME
}

/** A name with its machine, unless the name already IS the machine ("Spark" on Spark). */
export function qualifiedAgentLabel(label: string, machineName?: null | string, separator = ' · '): string {
  const machine = (machineName ?? '').trim()

  return !machine || label === machine ? label : `${label}${separator}${machine}`
}
