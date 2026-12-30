const uploadForm = document.querySelector("[data-upload]");

if (uploadForm) {
    const files = uploadForm.querySelector('input[type="file"]');
    const button = uploadForm.querySelector('button[type="submit"]');

    files.addEventListener("change", () => files.setCustomValidity(""));
    window.addEventListener("pageshow", () => {
        button.disabled = false;
        button.textContent = "Upload";
    });
    uploadForm.addEventListener("submit", (event) => {
        const selected = Array.from(files.files);
        const total = selected.reduce((bytes, file) => bytes + file.size, 0);
        if (selected.length > 100 || total > 100 * 1024 * 1024) {
            event.preventDefault();
            files.setCustomValidity("Choose up to 100 files totaling 100 MiB or less.");
            files.reportValidity();
            return;
        }
        button.disabled = true;
        button.textContent = "Uploading…";
    });
}

const preview = document.querySelector("[data-preview]");

if (preview) {
    const message = document.querySelector("[data-preview-error]");
    const showError = () => {
        message.hidden = false;
    };
    preview.addEventListener("error", showError);
    if (preview.error || (preview instanceof HTMLImageElement && preview.complete && !preview.naturalWidth)) {
        showError();
    }
}
