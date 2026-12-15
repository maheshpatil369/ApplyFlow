// Simulates a site that "uploads" the chosen file and then shows its name.
document.getElementById("resume").addEventListener("change", function (e) {
  var f = e.target.files[0];
  document.getElementById("resume-name").textContent = "Uploading…";
  setTimeout(function () { document.getElementById("resume-name").textContent = f ? f.name + " (uploaded)" : ""; }, 700);
});
