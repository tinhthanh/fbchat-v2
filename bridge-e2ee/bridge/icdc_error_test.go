package bridge

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
)

func TestAnnotateICDCError(t *testing.T) {
	tests := []struct {
		err  error
		want string
	}{
		{fmt.Errorf("failed to fetch ICDC metadata: %w", errors.New("unexpected status code 429")),
			"icdc_stage=fetch icdc_http_status=429: "},
		{errors.New("unexpected status code 403"), "icdc_stage=register icdc_http_status=403: "},
		{errors.New("ICDC registration returned non-200 inner status 400"),
			"icdc_stage=register icdc_inner_status=400: "},
		{fmt.Errorf("failed to fetch ICDC metadata: %w",
			errors.New(`failed to send request: Post "https://reg-e2ee.facebook.com/v2/fb_icdc_fetch": EOF`)),
			"icdc_stage=fetch icdc_error=network: "},
		{fmt.Errorf("failed to fetch ICDC metadata: %w", errors.New("failed to unmarshal response: invalid character '<'")),
			"icdc_stage=fetch icdc_error=bad_response: "},
		{errors.New("failed to decode device identities: bad"), "icdc_stage=register icdc_error=bad_identities: "},
		{errors.New("something new"), "icdc_stage=register icdc_error=other: "},
	}
	for _, test := range tests {
		got := annotateICDCError(test.err)
		if !strings.HasPrefix(got.Error(), test.want) {
			t.Errorf("annotateICDCError(%q) = %q, want prefix %q", test.err, got, test.want)
		}
		if !errors.Is(got, test.err) {
			t.Errorf("annotateICDCError(%q) does not wrap the original error", test.err)
		}
	}
}

func TestAnnotateICDCErrorKeepsNilAndCancellation(t *testing.T) {
	if annotateICDCError(nil) != nil {
		t.Fatal("nil error must stay nil")
	}
	wrapped := annotateICDCError(fmt.Errorf("failed to fetch ICDC metadata: %w", context.Canceled))
	if !errors.Is(wrapped, context.Canceled) {
		t.Fatal("cancellation must stay detectable through the label")
	}
}
