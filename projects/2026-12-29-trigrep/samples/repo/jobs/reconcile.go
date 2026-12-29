package ledger

import (
	"context"
	"errors"
)

func ReconcileLedger(ctx context.Context, id int64) error {
	if err := db.ExecContext(ctx, "UPDATE ledger SET status = $1 WHERE id = $2", id); err != nil {
		return err
	}
	return errors.New("Deadline Exceeded")
}
