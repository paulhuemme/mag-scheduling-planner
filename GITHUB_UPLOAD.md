# Put this project on GitHub

## Recommended: GitHub Desktop

1. Install [GitHub Desktop](https://desktop.github.com/) and sign in.
2. Extract the sharing ZIP. Open the extracted folder and confirm it contains `manage.py`, `README.md`, `.gitignore`, and the application folders.
3. In GitHub Desktop, choose **File → Add local repository**, then choose that project folder. If it says the folder is not a Git repository, follow **create a repository here**. Use the existing folder; do not create a second empty folder inside it. Keep the supplied `.gitignore` and README.
4. Review the Changes list. The database, `.env`, backups, logs, `.venv`, and `dist` should not appear. Commit the initial files if Desktop has not already done so.
5. Click **Publish repository**, keep **Keep this code private** selected, and publish to your account or the intended organization.
6. On GitHub, open the repository's **Settings → Collaborators** and invite the people who need access.

The ZIP is a transport file: extract it and publish its contents. Uploading only the ZIP to GitHub stores an archive rather than a browsable source project.

Official instructions: [Add an existing project with GitHub Desktop](https://docs.github.com/en/desktop/adding-and-cloning-repositories/adding-an-existing-project-to-github-using-github-desktop?platform=windows).

## Git command-line alternative

Run these commands inside the clean extracted folder:

```text
git init
git add .
git status
git commit -m "Initial scheduling application"
git branch -M main
```

On GitHub, create an **empty private repository**, leaving the README, license, and `.gitignore` options unselected because this project already contains its files. Replace `YOUR-ACCOUNT` and `YOUR-REPOSITORY` below with your repository details:

```text
git remote add origin https://github.com/YOUR-ACCOUNT/YOUR-REPOSITORY.git
git push -u origin main
```

Git may ask you to configure your name/email or authenticate to GitHub. Use your own account and the normal GitHub sign-in flow.

## Later updates

Keep one main working folder for Git. Commit changes there, pull collaborators' updates before editing, and push finished changes. Each collaborator follows the setup instructions in the README and uses their own `.env` and database. Shared source does not synchronize scheduling data between installations.
