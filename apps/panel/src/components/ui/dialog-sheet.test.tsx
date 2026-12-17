import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from "./alert-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "./dialog";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "./sheet";

describe("Dialog, AlertDialog y Sheet", () => {
  it("DialogContent usa superficie popover y etiqueta Cerrar en español", () => {
    render(
      <Dialog open={true}>
        <DialogContent>
          <DialogTitle>Detalles</DialogTitle>
          <DialogDescription>Contenido del diálogo</DialogDescription>
          <DialogFooter showCloseButton />
        </DialogContent>
      </Dialog>,
    );

    const dialog = screen.getByRole("dialog");
    expect(dialog.className).toContain("bg-popover");
    expect(dialog.className).not.toContain("bg-background");
    expect(screen.getAllByRole("button", { name: "Cerrar" })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
  });

  it("AlertDialogContent usa superficie popover", () => {
    render(
      <AlertDialog open={true}>
        <AlertDialogContent>
          <AlertDialogTitle>Confirmación</AlertDialogTitle>
          <AlertDialogDescription>¿Seguro?</AlertDialogDescription>
        </AlertDialogContent>
      </AlertDialog>,
    );

    const dialog = screen.getByRole("alertdialog");
    expect(dialog.className).toContain("bg-popover");
    expect(dialog.className).not.toContain("bg-background");
  });

  it("SheetContent usa superficie popover y etiqueta Cerrar en español", () => {
    render(
      <Sheet open={true}>
        <SheetContent>
          <SheetTitle>Panel lateral</SheetTitle>
          <SheetDescription>Opciones</SheetDescription>
        </SheetContent>
      </Sheet>,
    );

    const dialog = screen.getByRole("dialog");
    expect(dialog.className).toContain("bg-popover");
    expect(dialog.className).not.toContain("bg-background");
    expect(screen.getByRole("button", { name: "Cerrar" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
  });
});
