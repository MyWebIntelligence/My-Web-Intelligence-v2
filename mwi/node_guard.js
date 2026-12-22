'use strict'
// Loaded by Node before Mercury Parser (`local_network.node_environment`): the
// process opens no connection to the local network, whatever the name or the
// redirection that led there, nor to a socket of the machine, which
// `http://unix:/a/file:/path` names. The addresses are judged as in local_network.py.
const dns = require('dns')
const net = require('net')

const REFUSED = 'address of the local network, refused'

const local = new net.BlockList()
for (const [block, bits] of [
  ['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8],
  ['169.254.0.0', 16], ['172.16.0.0', 12], ['192.0.0.0', 24], ['192.0.2.0', 24],
  ['192.168.0.0', 16], ['198.18.0.0', 15], ['198.51.100.0', 24],
  ['203.0.113.0', 24], ['224.0.0.0', 3]]) local.addSubnet(block, bits, 'ipv4')
for (const [block, bits] of [
  ['2001::', 23], ['2001:db8::', 32], ['2002::', 16], ['3fff::', 20]]) local.addSubnet(block, bits, 'ipv6')

// The public internet of IPv6, and the blocks whose last 32 bits are an IPv4 address.
const global6 = new net.BlockList()
global6.addSubnet('2000::', 3, 'ipv6')
const carriers = new net.BlockList()
for (const block of ['::', '::ffff:0:0', '::ffff:0:0:0', '64:ff9b::']) carriers.addSubnet(block, 96, 'ipv6')

function isLocal (address) {
  address = address.split('%')[0]
  if (net.isIPv4(address)) return local.check(address, 'ipv4')
  if (carriers.check(address, 'ipv6')) {
    const groups = new URL(`http://[${address}]/`).hostname.slice(1, -1).split(':')
    const [high, low] = groups.slice(-2).map(group => parseInt(group || '0', 16))
    return local.check([high >> 8, high & 255, low >> 8, low & 255].join('.'), 'ipv4')
  }
  return !global6.check(address, 'ipv6') || local.check(address, 'ipv6')
}

const lookup = dns.lookup
dns.lookup = function (host, options, callback) {
  if (typeof options === 'function') [options, callback] = [{}, options]
  return lookup.call(dns, host, options, (error, found, family) => {
    const addresses = Array.isArray(found) ? found.map(one => one.address) : [found]
    if (!error && addresses.some(isLocal)) error = new Error(REFUSED)
    callback(error, found, family)
  })
}

// Neither an address written as such nor the path of a socket is looked up.
const connect = net.Socket.prototype.connect
net.Socket.prototype.connect = function (...args) {
  let target = Array.isArray(args[0]) ? args[0][0] : args[0]
  if (typeof target !== 'object') target = isNaN(target) ? { path: target } : { host: args[1] }
  const { host, path } = target || {}
  if (path || (typeof host === 'string' && net.isIP(host) && isLocal(host))) {
    process.nextTick(() => this.destroy(new Error(REFUSED)))
    return this
  }
  return connect.apply(this, args)
}

module.exports = { isLocal }
