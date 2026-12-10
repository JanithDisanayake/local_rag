import { memo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { citationNumber, remarkCitations } from "@/lib/citations";

interface MarkdownProps {
  children: string;
  /** How many passages the answer can cite. */
  passages?: number;
  onCite?: (number: number) => void;
}

/**
 * An answer. HTML in it shows as text, and pictures are never loaded: a file
 * in the folder could talk the model into a picture address that carries what
 * it read to someone else's server.
 */
export const Markdown = memo(function Markdown({ children, passages = 0, onCite }: MarkdownProps) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, [remarkCitations, { count: passages }]]}
        components={{
          a({ href, children }) {
            const number = citationNumber(href);
            if (number === null) {
              return (
                <a href={href} title={href} target="_blank" rel="noreferrer">
                  {children}
                </a>
              );
            }
            return (
              <button type="button" className="cite" aria-label={`Source ${number}`} onClick={() => onCite?.(number)}>
                {number}
              </button>
            );
          },
          img: ({ alt }) => <span className="text-muted-foreground">[picture{alt ? `: ${alt}` : ""}]</span>,
          table: ({ children }) => (
            <div className="overflow-x-auto">
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
});
