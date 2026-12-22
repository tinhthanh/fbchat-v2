package bridge

import (
	"bufio"
	"context"
	"net"
	"net/http"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/coder/websocket"
	"go.mau.fi/whatsmeow"
)

// connectRecorder is an HTTP CONNECT proxy that records the requested targets
// and refuses every tunnel, so the tests never leave the machine.
type connectRecorder struct {
	listener net.Listener
	mu       sync.Mutex
	targets  []string
	auth     []string
}

func newConnectRecorder(t *testing.T) *connectRecorder {
	t.Helper()
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	r := &connectRecorder{listener: listener}
	go func() {
		for {
			conn, err := listener.Accept()
			if err != nil {
				return
			}
			go r.serve(conn)
		}
	}()
	t.Cleanup(func() { listener.Close() })
	return r
}

func (r *connectRecorder) serve(conn net.Conn) {
	defer conn.Close()
	req, err := http.ReadRequest(bufio.NewReader(conn))
	if err != nil {
		return
	}
	r.mu.Lock()
	r.targets = append(r.targets, req.Method+" "+req.Host)
	r.auth = append(r.auth, req.Header.Get("Proxy-Authorization"))
	r.mu.Unlock()
	_, _ = conn.Write([]byte("HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n"))
}

func (r *connectRecorder) url() string { return "http://user:secret@" + r.listener.Addr().String() }

func (r *connectRecorder) saw(t *testing.T, target string) {
	t.Helper()
	r.mu.Lock()
	defer r.mu.Unlock()
	for i, got := range r.targets {
		if got == target {
			if r.auth[i] == "" {
				t.Fatalf("%s reached the proxy without Proxy-Authorization", target)
			}
			return
		}
	}
	t.Fatalf("proxy did not see %q (saw %v)", target, r.targets)
}

func TestParseProxy(t *testing.T) {
	tests := []struct {
		raw     string
		wantNil bool
		wantErr bool
	}{
		{raw: "", wantNil: true},
		{raw: "  ", wantNil: true},
		{raw: "http://fb-egress:8080"},
		{raw: "http://acc:pw@fb-egress:8080/"},
		{raw: "https://proxy.example:443"},
		{raw: "socks5://fb-egress:1080", wantErr: true},
		{raw: "fb-egress:8080", wantErr: true},
		{raw: "http://fb-egress", wantErr: true},
		{raw: "http://fb-egress:8080/path", wantErr: true},
		{raw: "http://fb-egress:8080?x=1", wantErr: true},
		{raw: "http://%zz", wantErr: true},
	}
	for _, test := range tests {
		got, err := parseProxy(test.raw)
		if (err != nil) != test.wantErr {
			t.Fatalf("parseProxy(%q) error = %v, wantErr %v", test.raw, err, test.wantErr)
		}
		if err == nil && (got == nil) != test.wantNil {
			t.Fatalf("parseProxy(%q) = %v, wantNil %v", test.raw, got, test.wantNil)
		}
	}
}

func TestParseProxyErrorHidesCredentials(t *testing.T) {
	_, err := parseProxy("ftp://acc:topsecret@fb-egress:8080")
	if err == nil {
		t.Fatal("want error")
	}
	if strings.Contains(err.Error(), "topsecret") {
		t.Fatalf("error leaks the proxy password: %v", err)
	}
}

func TestNewClientRejectsBadProxy(t *testing.T) {
	_, err := NewClient(&ClientConfig{
		Cookies:        map[string]string{"c_user": "1", "xs": "x"},
		Platform:       "facebook",
		E2EEMemoryOnly: true,
		LogLevel:       "none",
		Proxy:          "socks5://fb-egress:1080",
	})
	if err == nil {
		t.Fatal("NewClient accepted an unsupported proxy; it must fail instead of connecting directly")
	}
}

func newProxiedClient(t *testing.T, proxy string) *Client {
	t.Helper()
	c, err := NewClient(&ClientConfig{
		Cookies:        map[string]string{"c_user": "1", "xs": "x"},
		Platform:       "facebook",
		E2EEMemoryOnly: true,
		LogLevel:       "none",
		Proxy:          proxy,
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(c.Disconnect)
	return c
}

func TestMessagixHTTPUsesProxy(t *testing.T) {
	proxy := newConnectRecorder(t)
	c := newProxiedClient(t, proxy.url())
	resp, err := c.Messagix.GetHTTP().HTTP.Get("https://www.facebook.com/robots.txt")
	if err == nil {
		resp.Body.Close()
		t.Fatal("request succeeded although the proxy refused the tunnel")
	}
	proxy.saw(t, "CONNECT www.facebook.com:443")
}

func TestMessagixWebsocketUsesProxy(t *testing.T) {
	proxy := newConnectRecorder(t)
	c := newProxiedClient(t, proxy.url())
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	conn, _, err := websocket.Dial(ctx, "wss://gateway.facebook.com/ws/lightspeed", c.Messagix.GetHTTP().GetWebsocketDialer())
	if err == nil {
		conn.CloseNow()
		t.Fatal("websocket connected although the proxy refused the tunnel")
	}
	proxy.saw(t, "CONNECT gateway.facebook.com:443")
}

func TestDownloadMediaUsesProxy(t *testing.T) {
	proxy := newConnectRecorder(t)
	c := newProxiedClient(t, proxy.url())
	if _, err := c.DownloadMedia("https://scontent.xx.fbcdn.net/v/file.jpg"); err == nil {
		t.Fatal("download succeeded although the proxy refused the tunnel")
	}
	proxy.saw(t, "CONNECT scontent.xx.fbcdn.net:443")
}

func TestE2EEWebsocketUsesProxy(t *testing.T) {
	proxy := newConnectRecorder(t)
	c := newProxiedClient(t, proxy.url())
	e2ee := whatsmeow.NewClient(c.DeviceStore.Device, nil)
	e2ee.MessengerConfig = &whatsmeow.MessengerConfig{
		UserAgent:    "test",
		BaseURL:      "https://web.facebook.com",
		WebsocketURL: "wss://web-chat-e2ee.facebook.com/ws/chat",
	}
	applyE2EEProxy(e2ee, c.proxyURL)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := e2ee.ConnectContext(ctx); err == nil {
		e2ee.Disconnect()
		t.Fatal("E2EE socket connected although the proxy refused the tunnel")
	}
	proxy.saw(t, "CONNECT web-chat-e2ee.facebook.com:443")
}

func TestNoProxyKeepsDefaults(t *testing.T) {
	if mediaTransport(nil) != nil {
		t.Fatal("without a proxy DownloadMedia must keep net/http's default transport")
	}
	applyE2EEProxy(nil, nil) // no panic
	c := newProxiedClient(t, "")
	if c.proxyURL != nil {
		t.Fatal("empty Proxy must not set a proxy")
	}
}
