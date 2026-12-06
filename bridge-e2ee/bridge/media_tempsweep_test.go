package bridge

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestSweepStaleMediaTempFilesRemovesOnlyOldMediaTemps(t *testing.T) {
	dir := t.TempDir()
	now := time.Now()
	write := func(name string, age time.Duration) string {
		t.Helper()
		path := filepath.Join(dir, name)
		if err := os.WriteFile(path, []byte("x"), 0o600); err != nil {
			t.Fatal(err)
		}
		stamp := now.Add(-age)
		if err := os.Chtimes(path, stamp, stamp); err != nil {
			t.Fatal(err)
		}
		return path
	}
	stale := write(e2eeMediaTempPrefix+"111", 2*time.Hour)
	fresh := write(e2eeMediaTempPrefix+"222", time.Minute)
	other := write("fbchat-health.json", 2*time.Hour)
	if err := os.Mkdir(filepath.Join(dir, e2eeMediaTempPrefix+"dir"), 0o700); err != nil {
		t.Fatal(err)
	}

	if got := SweepStaleMediaTempFiles(dir, StaleMediaTempAge, now); got != 1 {
		t.Fatalf("removed = %d, want 1", got)
	}
	if _, err := os.Stat(stale); !os.IsNotExist(err) {
		t.Errorf("stale media temp still exists (err=%v)", err)
	}
	for _, keep := range []string{fresh, other, filepath.Join(dir, e2eeMediaTempPrefix+"dir")} {
		if _, err := os.Stat(keep); err != nil {
			t.Errorf("%s was removed: %v", filepath.Base(keep), err)
		}
	}
}

func TestSweepStaleMediaTempFilesMissingDirectory(t *testing.T) {
	if got := SweepStaleMediaTempFiles(filepath.Join(t.TempDir(), "missing"), time.Hour, time.Now()); got != 0 {
		t.Fatalf("removed = %d, want 0", got)
	}
}
