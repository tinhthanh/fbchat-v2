package bridge

import (
	"fmt"
	"net/http"
	"net/url"
	"strings"

	"go.mau.fi/util/exhttp"
	"go.mau.fi/whatsmeow"
)

// parseProxy validates ClientConfig.Proxy: an HTTP CONNECT proxy
// ("http://[user:pass@]host:port"). Empty means no proxy (nil, nil).
//
// Only http and https are accepted. A proxy is how a deployment pins the
// session's egress IP, so a value that cannot be used must fail the client
// instead of silently connecting from the host's own IP.
func parseProxy(raw string) (*url.URL, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return nil, nil
	}
	parsed, err := url.Parse(raw)
	if err != nil {
		return nil, fmt.Errorf("invalid proxy URL")
	}
	if parsed.Scheme != "http" && parsed.Scheme != "https" {
		return nil, fmt.Errorf("unsupported proxy scheme %q (use http or https)", parsed.Scheme)
	}
	if parsed.Hostname() == "" || parsed.Port() == "" {
		return nil, fmt.Errorf("proxy URL needs a host and a port")
	}
	if (parsed.Path != "" && parsed.Path != "/") || parsed.RawQuery != "" || parsed.Fragment != "" {
		return nil, fmt.Errorf("proxy URL must not have a path or query")
	}
	return parsed, nil
}

// clientSettings returns the messagix HTTP settings. The proxy applies to every
// messagix request and to its websocket dialer (both are built from these
// settings), so it must be set here, before messagix.NewClient captures them.
func clientSettings(proxyURL *url.URL) (exhttp.ClientSettings, error) {
	settings := exhttp.ClientSettings{}
	if proxyURL == nil {
		return settings, nil
	}
	return settings.WithProxy(proxyURL.String())
}

// applyE2EEProxy routes the whatsmeow websocket and its media transfers
// through the proxy. Without a proxy whatsmeow keeps its default (the
// https_proxy environment variable, like net/http).
func applyE2EEProxy(cli *whatsmeow.Client, proxyURL *url.URL) {
	if cli == nil || proxyURL == nil {
		return
	}
	cli.SetProxy(http.ProxyURL(proxyURL))
}

// mediaTransport is the transport of DownloadMedia: the proxy when set,
// otherwise net/http's default.
func mediaTransport(proxyURL *url.URL) http.RoundTripper {
	if proxyURL == nil {
		return nil
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = http.ProxyURL(proxyURL)
	return transport
}
