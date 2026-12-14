/**
 * The class name that gives a shared `data-table` the navy heading-band header (T-261).
 *
 * Needed because the class lives in a CSS Module (ui.module.css); pages import this constant and
 * add it to their `<table className="data-table ... ">`.
 */
import styles from "@/components/ui/ui.module.css";

/** Add to a table's className to get the banded header row. */
export const BANDED_TABLE_CLASS: string = styles.bandTable;
