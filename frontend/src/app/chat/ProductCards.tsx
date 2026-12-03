import type { ProductCard } from "@/lib/chatApi";
import styles from "./chat.module.css";

// Only ordinary web addresses are ever turned into links or images (the backend checks too).
const isWebUrl = (value: string) => /^https?:\/\//i.test(value);

// The products the assistant named. Price, stock and link come from the store, not from the AI's words.
export default function ProductCards({ products }: { products: ProductCard[] }) {
  return (
    <ul className={styles.cards} aria-label="Products mentioned in the answer">
      {products.map((product) => (
        <li key={product.id} className={styles.card}>
          {product.image_url && /^https:\/\//i.test(product.image_url) && (
            // A plain <img>: these pictures come from the store's own address, so they cannot go through Next's image setup.
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={product.image_url}
              alt=""
              loading="lazy"
              referrerPolicy="no-referrer"
              className={styles.cardImage}
            />
          )}
          <div className={styles.cardBody}>
            {isWebUrl(product.url) ? (
              <a href={product.url} target="_blank" rel="noopener noreferrer nofollow" className={styles.cardTitle}>
                {product.title}
              </a>
            ) : (
              <span className={styles.cardTitle}>{product.title}</span>
            )}
            {product.price_display && <span className={styles.cardPrice}>{product.price_display}</span>}
            <span className={product.in_stock ? styles.inStock : styles.outOfStock}>
              {product.in_stock ? "In stock" : "Out of stock"}
            </span>
          </div>
        </li>
      ))}
    </ul>
  );
}
