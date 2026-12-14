// OPT-IN ONLY - not loaded automatically anywhere in this devcontainer.
//
// Fallback for a specific Node.js tool that ignores NODE_EXTRA_CA_CERTS / the
// system trust store and hard-fails TLS even after the Glassgate CA has
// been installed. This disables TLS validation for that process's ENTIRE outbound
// TLS stack (not just proxied traffic), so only ever apply it to the one
// stubborn process, never globally:
//
//   NODE_OPTIONS="--require /shared/bypass.js" <that-one-tool>
//
// Prefer fixing trust properly first (system CA store + SSL_CERT_FILE /
// NODE_EXTRA_CA_CERTS, both already wired via devcontainer.json containerEnv)
// before reaching for this.
const tls = require('tls');
const fs = require('fs');

// 1. Completely bypass certificate validation
process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';

// 2. Bypass hostname pinning / identity validation
tls.checkServerIdentity = function (_host, _cert) {
    return undefined; // returning undefined signifies validation success
};

// 3. (Optional) Inject a specific CA if using an external explicit proxy
if (process.env.CUSTOM_CA_PATH && fs.existsSync(process.env.CUSTOM_CA_PATH)) {
    const origCreateSecureContext = tls.createSecureContext;
    tls.createSecureContext = function (options) {
        const ctx = origCreateSecureContext.apply(this, arguments);
        ctx.context.addCACert(fs.readFileSync(process.env.CUSTOM_CA_PATH));
        return ctx;
    };
}
