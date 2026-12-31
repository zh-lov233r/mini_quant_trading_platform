import styles from "./DateRange.module.css";

export function DateRange({ start, end, separator = "—", suffix }: {
  start: string;
  end: string | null;
  separator?: string;
  suffix?: string;
}) {
  return (
    <span className={styles.range}>
      <span><time dateTime={start}>{start}</time> {separator}</span>{" "}
      {end && <time dateTime={end}>{end}</time>}
      {suffix && <> <span>· {suffix}</span></>}
    </span>
  );
}
